package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"
)

type stubSessions struct {
	mu      sync.Mutex
	session *egressSession
	reports [][]blockedItem
	asked   []string
}

func (s *stubSessions) Session(_ context.Context, workspace, secret string) (*egressSession, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.asked = append(s.asked, workspace)
	if workspace != "ws1" || secret != "s3cret" {
		return nil, fmt.Errorf("unknown workspace")
	}
	copied := *s.session
	return &copied, nil
}

func (s *stubSessions) Report(_ context.Context, _ *egressSession, items []blockedItem) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.reports = append(s.reports, items)
	return nil
}

func testCA(t *testing.T) ([]byte, []byte, *x509.CertPool) {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	template := &x509.Certificate{
		SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "KubbiAI egress test CA"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
		IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign,
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	keyDER, _ := x509.MarshalECPrivateKey(key)
	pool := x509.NewCertPool()
	cert, _ := x509.ParseCertificate(der)
	pool.AddCert(cert)
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: keyDER}), pool
}

func prefix(value string) *string { return &value }

func TestEgressProxyEnforcesTheWorkspaceRules(t *testing.T) {
	upstream := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprintf(w, "%s %s %s", r.Method, r.Host, r.URL.Path)
	}))
	defer upstream.Close()
	caPEM, keyPEM, pool := testCA(t)
	team := 3
	source := &stubSessions{session: &egressSession{
		Workspace: "ws1", TeamID: &team, Repo: "acme/api", Phase: "prepare",
		Rules: []egressRule{
			{Host: "allowed.test", PathPrefix: prefix("/ok/"), Methods: "read", Phase: "prepare"},
			{Host: "write.test", Methods: "all", Phase: "both"},
			{Host: "evil.test", Methods: "all", Phase: "both"},
			{Host: "agent-only.test", Methods: "all", Phase: "agent"},
		},
		Deny: []string{"evil.test"},
	}}
	proxy, err := newEgressProxy(source, caPEM, keyPEM, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	proxy.allowPrivate = true
	address := upstream.Listener.Addr().String()
	proxy.upstream.DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, address)
	}
	proxy.upstream.TLSClientConfig = &tls.Config{InsecureSkipVerify: true} // #nosec G402 -- test upstream only
	front := httptest.NewServer(proxy)
	defer front.Close()

	client := func(user string) *http.Client {
		proxyURL, _ := url.Parse(front.URL)
		if user != "" {
			proxyURL.User = url.UserPassword(user, "s3cret")
		}
		return &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{
			Proxy: http.ProxyURL(proxyURL), TLSClientConfig: &tls.Config{RootCAs: pool, MinVersion: tls.VersionTLS12},
		}}
	}
	do := func(c *http.Client, method, target string) (int, string, error) {
		request, _ := http.NewRequest(method, target, strings.NewReader(""))
		response, err := c.Do(request)
		if err != nil {
			return 0, "", err
		}
		defer response.Body.Close()
		body, _ := io.ReadAll(response.Body)
		return response.StatusCode, string(body), nil
	}
	ws := client("ws1")
	// Read-only under the prefix: through, over TLS opened by the proxy's own CA.
	if status, body, err := do(ws, "GET", "https://allowed.test/ok/pkg.tgz?token=abc"); err != nil || status != 200 || body != "GET allowed.test /ok/pkg.tgz" {
		t.Fatalf("allowed GET: %d %q %v", status, body, err)
	}
	// Same host: a write, or a path outside the prefix, is refused.
	if status, body, _ := do(ws, "POST", "https://allowed.test/ok/pkg.tgz"); status != 403 || !strings.Contains(body, "POST /ok/pkg.tgz") {
		t.Fatalf("POST under a read-only rule: %d %q", status, body)
	}
	if status, _, _ := do(ws, "GET", "https://allowed.test/admin?token=zzz"); status != 403 {
		t.Fatalf("outside the prefix: %d", status)
	}
	if status, _, _ := do(ws, "PUT", "https://write.test/x"); status != 200 {
		t.Fatalf("all methods rule: %d", status)
	}
	// No rule, a denied host, an agent-only rule in the prepare phase, an IP: refused at CONNECT.
	for _, target := range []string{"https://other.test/", "https://evil.test/", "https://agent-only.test/", "https://203.0.113.9/"} {
		if _, _, err := do(ws, "GET", target); err == nil || !strings.Contains(err.Error(), "Forbidden") {
			t.Fatalf("%s: %v", target, err)
		}
	}
	// Without credentials, or with someone else's: 407.
	if _, _, err := do(client(""), "GET", "https://allowed.test/ok/x"); err == nil || !strings.Contains(err.Error(), "Proxy Authentication Required") {
		t.Fatalf("anonymous: %v", err)
	}
	if _, _, err := do(client("ws2"), "GET", "https://allowed.test/ok/x"); err == nil {
		t.Fatal("unknown workspace went through")
	}
	// Refusals go to the platform, without query strings.
	proxy.flush(context.Background())
	var reported []blockedItem
	for _, batch := range source.reports {
		reported = append(reported, batch...)
	}
	seen := map[string]bool{}
	for _, item := range reported {
		seen[item.Host+" "+item.Method+" "+item.Path] = true
		if strings.Contains(item.Path, "token") {
			t.Fatalf("query leaked into a report: %+v", item)
		}
	}
	for _, want := range []string{"allowed.test POST /ok/pkg.tgz", "allowed.test GET /admin", "other.test CONNECT ", "evil.test CONNECT "} {
		if !seen[want] {
			t.Fatalf("missing report %q in %v", want, seen)
		}
	}
	// The session is cached: one platform question for many requests.
	if len(source.asked) > 3 {
		t.Fatalf("session asked %d times", len(source.asked))
	}
}

func TestEgressProxyNeverDialsPrivateAddresses(t *testing.T) {
	caPEM, keyPEM, _ := testCA(t)
	proxy, err := newEgressProxy(&stubSessions{}, caPEM, keyPEM, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	for _, address := range []string{"127.0.0.1:443", "10.0.0.5:443", "169.254.169.254:80", "100.64.1.1:443", "[::1]:443", "[fd00::1]:443", "192.168.1.1:443"} {
		if proxy.control("tcp", address, nil) == nil {
			t.Fatalf("%s was allowed", address)
		}
	}
	if err := proxy.control("tcp", "8.8.8.8:443", nil); err != nil {
		t.Fatalf("public address refused: %v", err)
	}
}

func TestLearningModeAllowsThePreparePhaseOnly(t *testing.T) {
	session := &egressSession{Phase: "prepare", Learning: true, Deny: []string{"pastebin.com"}}
	if !session.allows("anything.example", "POST", "/") || session.allows("pastebin.com", "GET", "/") {
		t.Fatal("learning mode in prepare")
	}
	session.Phase = "agent"
	if session.allows("anything.example", "GET", "/") {
		t.Fatal("learning mode leaked into the agent phase")
	}
}
