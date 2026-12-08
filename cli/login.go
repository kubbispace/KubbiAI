package main

import (
	"context"
	"crypto/subtle"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"time"
)

func (c *client) login(ctx context.Context, server string, noBrowser bool) (credential, error) {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Minute)
	defer cancel()
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return credential{}, errors.New("could not open local authentication callback listener")
	}
	callback := "http://" + listener.Addr().String() + "/callback"
	state, verifier := randomString(), randomString()
	codes := make(chan string, 1)
	mux := http.NewServeMux()
	mux.HandleFunc("/callback", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Referrer-Policy", "no-referrer")
		if r.Method != "GET" || r.Host != listener.Addr().String() || subtle.ConstantTimeCompare([]byte(r.URL.Query().Get("state")), []byte(state)) != 1 {
			http.Error(w, "Invalid callback.", 400)
			return
		}
		code := r.URL.Query().Get("code")
		if len(code) < 32 || len(code) > 256 {
			http.Error(w, "Authorization did not complete.", 400)
			return
		}
		select {
		case codes <- code:
			fmt.Fprintln(w, "Authorization received. Return to your terminal to verify the connection.")
		default:
			http.Error(w, "Callback already received.", 409)
		}
	})
	httpServer := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 10 * time.Second}
	go func() { _ = httpServer.Serve(listener) }()
	defer httpServer.Close()
	var started struct {
		URL string `json:"authorization_url"`
	}
	err = c.request(ctx, "POST", server+"/kubbi/auth/start", "", map[string]string{
		"redirect_uri": callback, "code_challenge": pkce(verifier), "state": state}, &started)
	if err != nil {
		return credential{}, err
	}
	base, _ := url.Parse(server)
	auth, err := url.Parse(started.URL)
	if err != nil || auth.Scheme != base.Scheme || auth.Host != base.Host || auth.Path != "/kubbi/login" || auth.User != nil {
		return credential{}, errors.New("unexpected authentication URL")
	}
	fmt.Fprintln(c.Out, "Open this link to sign in:\n"+started.URL)
	if !noBrowser {
		_ = c.Open(started.URL)
	}
	select {
	case code := <-codes:
		var cred credential
		err = c.request(ctx, "POST", server+"/kubbi/auth/exchange", "", map[string]string{"code": code, "code_verifier": verifier}, &cred)
		if err != nil {
			return credential{}, err
		}
		if cred.Token == "" || cred.Expires <= float64(time.Now().Unix()) || cred.Subject == "" {
			return credential{}, errors.New("invalid credential")
		}
		return cred, nil
	case <-ctx.Done():
		return credential{}, errors.New("authentication cancelled or expired")
	}
}
