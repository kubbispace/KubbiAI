package main

import (
	"bytes"
	"context"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type memoryVault map[string]string

func (v memoryVault) Get(k string) (string, error) {
	s, ok := v[k]
	if !ok {
		return "", errors.New("missing")
	}
	return s, nil
}
func (v memoryVault) Set(k, s string) error { v[k] = s; return nil }
func (v memoryVault) Delete(k string) error { delete(v, k); return nil }

func TestLoginUsesPKCEAndValidatesCallback(t *testing.T) {
	var redirect, state, expected string
	var server *httptest.Server
	server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/kubbi/auth/start":
			var body map[string]string
			_ = json.NewDecoder(r.Body).Decode(&body)
			redirect, state, expected = body["redirect_uri"], body["state"], body["code_challenge"]
			_ = json.NewEncoder(w).Encode(map[string]string{"authorization_url": server.URL + "/kubbi/login?handoff=demo"})
		case "/kubbi/auth/exchange":
			var body map[string]string
			_ = json.NewDecoder(r.Body).Decode(&body)
			if pkce(body["code_verifier"]) != expected || body["code"] != strings.Repeat("c", 43) {
				t.Error("PKCE or one-time code mismatch")
				w.WriteHeader(400)
				return
			}
			_ = json.NewEncoder(w).Encode(credential{Token: "private-gateway-token", Subject: "analyst", Expires: float64(time.Now().Unix() + 3600)})
		default:
			w.WriteHeader(404)
		}
	}))
	defer server.Close()
	output := &bytes.Buffer{}
	c := &client{HTTP: server.Client(), Vault: memoryVault{}, Out: output, ConfigPath: filepath.Join(t.TempDir(), "config.json")}
	c.Open = func(target string) error {
		if !strings.HasPrefix(target, server.URL+"/kubbi/login?") {
			t.Error("unexpected login URL")
		}
		// An unrelated local navigation must not complete the login.
		bad, err := http.Get(redirect + "?state=wrong&code=" + strings.Repeat("c", 43))
		if err != nil {
			return err
		}
		if bad.StatusCode != 400 {
			t.Error("invalid state accepted")
		}
		bad.Body.Close()
		good, err := http.Get(redirect + "?" + url.Values{"state": {state}, "code": {strings.Repeat("c", 43)}}.Encode())
		if err != nil {
			return err
		}
		good.Body.Close()
		return nil
	}
	cred, err := c.authenticate(context.Background(), server.URL, false, false)
	if err != nil {
		t.Fatal(err)
	}
	if cred.Subject != "analyst" {
		t.Fatal("incorrect identity")
	}
	if strings.Contains(output.String(), cred.Token) {
		t.Fatal("token leaked to terminal")
	}
	if stored, _ := c.Vault.Get(account(server.URL)); !strings.Contains(stored, cred.Token) {
		t.Fatal("credential not stored")
	}
}

func TestLoginRejectsDifferentAuthorizationOrigin(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]string{"authorization_url": "https://other.invalid/kubbi/login"})
	}))
	defer server.Close()
	c := &client{HTTP: server.Client(), Out: io.Discard, Open: func(string) error { t.Fatal("opened unexpected origin"); return nil }}
	if _, err := c.login(context.Background(), server.URL, false); err == nil {
		t.Fatal("unexpected origin accepted")
	}
}

func TestServerAndChildCredentialBoundaries(t *testing.T) {
	for _, raw := range []string{"http://example.com", "http://localhost.evil:80", "https://u:p@example.com", "https://example.com/?token=secret", "file:///tmp/x"} {
		if _, err := validateServer(raw, true); err == nil {
			t.Errorf("accepted %s", raw)
		}
	}
	if _, err := validateServer("http://127.0.0.1:8081", false); err == nil {
		t.Fatal("production HTTP accepted")
	}
	if _, err := validateServer("http://127.0.0.1:8081", true); err != nil {
		t.Fatal(err)
	}
	env := strings.Join(childEnvironment([]string{"PATH=/bin", "OPENCODE_PASSWORD=old-admin", "OPENCODE_SERVER_PASSWORD=old-admin", "OPENCODE_CONFIG_CONTENT=untrusted", "KUBBIAI_TOKEN=root"}, "short-ticket"), "\n")
	if strings.Contains(env, "old-admin") || strings.Contains(env, "untrusted") || strings.Contains(env, "=root") {
		t.Fatal("inherited unsafe override")
	}
	if !strings.Contains(env, "OPENCODE_PASSWORD=short-ticket") {
		t.Fatal("missing scoped ticket")
	}
}

func TestWorkspaceSelectionNeverFallsBackToForeignWorkspace(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/kubbi/workspaces" {
			t.Error("must not request foreign connection")
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"workspaces": []workspace{{ID: "allowed", Asset: "asset-a"}}})
	}))
	defer server.Close()
	c := &client{HTTP: server.Client(), Out: io.Discard}
	if _, err := c.connect(context.Background(), server.URL, credential{Token: "root"}, "foreign"); err == nil {
		t.Fatal("accepted foreign workspace")
	}
}

func TestConfigurationContainsNoCredential(t *testing.T) {
	c := &client{ConfigPath: filepath.Join(t.TempDir(), "kubbiai", "config.json")}
	want := config{Server: "https://ai.example.invalid", Workspace: "analyst"}
	if err := c.writeConfig(want); err != nil {
		t.Fatal(err)
	}
	if got := c.readConfig(); got != want {
		t.Fatalf("unexpected config: %+v", got)
	}
}

func TestHTTPFailureDoesNotPrintProviderBody(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(500)
		_, _ = w.Write([]byte("private-provider-token"))
	}))
	defer server.Close()
	c := &client{HTTP: server.Client()}
	err := c.request(context.Background(), "GET", server.URL, "", nil, nil)
	if err == nil || strings.Contains(err.Error(), "private-provider-token") {
		t.Fatal("unsafe HTTP error")
	}
}

func TestCorporateCAIsVerifiedForGateway(t *testing.T) {
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]string{"subject": "analyst"})
	}))
	defer server.Close()
	root := t.TempDir()
	ca := filepath.Join(root, "ca.pem")
	if err := os.WriteFile(ca, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw}), 0600); err != nil {
		t.Fatal(err)
	}
	vault := memoryVault{}
	stored, _ := json.Marshal(credential{Token: "private", Subject: "analyst", Expires: float64(time.Now().Unix() + 3600)})
	vault[account(server.URL)] = string(stored)
	c := &client{HTTP: &http.Client{Timeout: time.Second}, Vault: vault, Out: io.Discard, ConfigPath: filepath.Join(root, "config.json")}
	c.Open = func(string) error { t.Fatal("cached authentication unexpectedly rejected"); return nil }
	if err := c.run(context.Background(), []string{"login", "--server", server.URL, "--ca-file", ca}); err != nil {
		t.Fatal(err)
	}
	if err := c.run(context.Background(), []string{"ai", "login", "--server", server.URL, "--ca-file", ca}); err != nil {
		t.Fatal(err)
	}
}
