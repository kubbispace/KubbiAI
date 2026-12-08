package main

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestPiChatStreamsWithoutNativeClient(t *testing.T) {
	var prompts int
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer scoped-ticket" {
			t.Error("missing scoped credential")
			w.WriteHeader(401)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/session":
			fmt.Fprint(w, `{"data":{"id":"ses_demo"}}`)
		case "/api/session/ses_demo/context":
			fmt.Fprint(w, `{"data":{"status":"idle","messages":[]}}`)
		case "/api/session/ses_demo/prompt":
			prompts++
			fmt.Fprint(w, `{"data":{"accepted":true}}`)
		case "/api/event":
			w.Header().Set("Content-Type", "text/event-stream")
			fmt.Fprint(w, "data: {\"type\":\"snapshot\",\"status\":\"running\"}\n\ndata: {\"type\":\"tool_start\",\"tool\":\"elk.logs\"}\n\ndata: {\"type\":\"text_delta\",\"text\":\"Evidence \"}\n\ndata: {\"type\":\"text_replace\",\"text\":\"Evidence collected.\"}\n\ndata: {\"type\":\"status\",\"status\":\"idle\"}\n\n")
		default:
			w.WriteHeader(404)
		}
	}))
	defer server.Close()
	output := new(bytes.Buffer)
	c := &client{HTTP: server.Client(), Out: output}
	target := connection{credential: credential{Token: "scoped-ticket"}, Server: server.URL, Engine: "pi"}
	if err := c.piChat(context.Background(), target, "", strings.NewReader("Check the logs\n/exit\n")); err != nil {
		t.Fatal(err)
	}
	if prompts != 1 || !strings.Contains(output.String(), "[tool: elk.logs]") || !strings.Contains(output.String(), "Evidence collected.") {
		t.Fatalf("unexpected chat output %q", output.String())
	}
}

func TestPiSessionPathCannotSelectArbitraryEndpoint(t *testing.T) {
	c := &client{Out: new(bytes.Buffer)}
	if err := c.piChat(context.Background(), connection{}, "../private", strings.NewReader("")); err == nil {
		t.Fatal("unsafe session accepted")
	}
}
