// Task workspaces (docs/task-workspaces.md §6): the egress proxy every workspace pod goes through.
//
// A workspace authenticates with Proxy-Authorization (its id and secret); the platform answers that
// workspace's phase and compiled allowlist. HTTPS is opened with a leaf certificate from the proxy's
// own CA (which the workspace trusts), so method and path rules hold for HTTPS too; the request then
// goes to the real host with normal TLS verification. Connections to private, loopback, link-local
// and metadata addresses are refused even for an allowed host. Refused requests are reported to the
// platform, aggregated per repository, for people to grant or ignore.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/netip"
	"os"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	proxySessionTTL  = 10 * time.Second
	proxyCertTTL     = 24 * time.Hour
	proxyMaxCerts    = 2000
	proxyReportEvery = 5 * time.Second
	proxyMaxPending  = 500
)

// egressRule mirrors the platform's compiled rule (operations/domain/egress.py).
type egressRule struct {
	Host       string  `json:"host"`
	Subdomains bool    `json:"subdomains"`
	PathPrefix *string `json:"path_prefix"`
	Methods    string  `json:"methods"`
	Phase      string  `json:"phase"`
}

type egressSession struct {
	Workspace string       `json:"workspace"`
	TeamID    *int         `json:"team_id"`
	Repo      string       `json:"repo"`
	Phase     string       `json:"phase"`
	Rules     []egressRule `json:"rules"`
	Deny      []string     `json:"deny"`
	Learning  bool         `json:"learning"`
	fetched   time.Time
}

// sessionSource answers a workspace's session from its proxy credentials (the platform, or a stub).
type sessionSource interface {
	Session(ctx context.Context, workspace, secret string) (*egressSession, error)
	Report(ctx context.Context, session *egressSession, items []blockedItem) error
}

type blockedItem struct {
	Host   string `json:"host"`
	Port   int    `json:"port"`
	Method string `json:"method"`
	Path   string `json:"path,omitempty"`
	Phase  string `json:"phase"`
	Step   string `json:"step,omitempty"`
}

func hostMatches(rule egressRule, host string) bool {
	return host == rule.Host || (rule.Subdomains && strings.HasSuffix(host, "."+rule.Host))
}

func denied(session *egressSession, host string) bool {
	for _, d := range session.Deny {
		if host == d || strings.HasSuffix(host, "."+d) {
			return true
		}
	}
	return false
}

// allows mirrors operations/domain/egress.py `decide`.
func (s *egressSession) allows(host, method, path string) bool {
	host = strings.TrimSuffix(strings.ToLower(host), ".")
	if denied(s, host) {
		return false
	}
	if s.Learning && s.Phase == "prepare" {
		return true
	}
	for _, rule := range s.Rules {
		if (rule.Phase != s.Phase && rule.Phase != "both") || !hostMatches(rule, host) {
			continue
		}
		if rule.PathPrefix != nil && !strings.HasPrefix(path, *rule.PathPrefix) {
			continue
		}
		if rule.Methods == "read" && method != http.MethodGet && method != http.MethodHead && method != http.MethodOptions {
			continue
		}
		return true
	}
	return false
}

// mayReach: is there any rule for this host in this phase (before TLS, for CONNECT)?
func (s *egressSession) mayReach(host string) bool {
	host = strings.TrimSuffix(strings.ToLower(host), ".")
	if denied(s, host) {
		return false
	}
	if s.Learning && s.Phase == "prepare" {
		return true
	}
	for _, rule := range s.Rules {
		if (rule.Phase == s.Phase || rule.Phase == "both") && hostMatches(rule, host) {
			return true
		}
	}
	return false
}

// Public addresses only: an allowed name never reaches the cluster, the node or metadata services.
func publicAddress(addr netip.Addr) bool {
	addr = addr.Unmap()
	return addr.IsGlobalUnicast() && !addr.IsPrivate() && !addr.IsLoopback() && !addr.IsLinkLocalUnicast() &&
		!netip.MustParsePrefix("100.64.0.0/10").Contains(addr) && !netip.MustParsePrefix("fc00::/7").Contains(addr)
}

type egressProxy struct {
	source       sessionSource
	ca           *x509.Certificate
	caKey        *ecdsa.PrivateKey
	upstream     *http.Transport
	allowPrivate bool // tests only
	mu           sync.Mutex
	sessions     map[string]*egressSession
	certs        map[string]*tls.Certificate
	pending      map[*egressSession][]blockedItem
	log          io.Writer
}

func newEgressProxy(source sessionSource, caPEM, keyPEM []byte, log io.Writer) (*egressProxy, error) {
	certBlock, _ := pem.Decode(caPEM)
	keyBlock, _ := pem.Decode(keyPEM)
	if certBlock == nil || keyBlock == nil {
		return nil, errors.New("invalid CA certificate or key")
	}
	ca, err := x509.ParseCertificate(certBlock.Bytes)
	if err != nil {
		return nil, err
	}
	key, err := x509.ParseECPrivateKey(keyBlock.Bytes)
	if err != nil {
		parsed, e := x509.ParsePKCS8PrivateKey(keyBlock.Bytes)
		k, ok := parsed.(*ecdsa.PrivateKey)
		if e != nil || !ok {
			return nil, errors.New("the CA key must be ECDSA")
		}
		key = k
	}
	p := &egressProxy{
		source: source, ca: ca, caKey: key, log: log,
		sessions: map[string]*egressSession{}, certs: map[string]*tls.Certificate{}, pending: map[*egressSession][]blockedItem{},
	}
	dialer := &net.Dialer{Timeout: 10 * time.Second, Control: p.control}
	p.upstream = &http.Transport{
		Proxy:                 nil,
		DialContext:           dialer.DialContext,
		ForceAttemptHTTP2:     true,
		TLSHandshakeTimeout:   10 * time.Second,
		ResponseHeaderTimeout: 60 * time.Second,
		MaxIdleConnsPerHost:   8,
		TLSClientConfig:       &tls.Config{MinVersion: tls.VersionTLS12},
	}
	return p, nil
}

// control refuses, at connect time, any address that is not public (DNS rebinding included).
func (p *egressProxy) control(_, address string, _ syscall.RawConn) error {
	if p.allowPrivate {
		return nil
	}
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return err
	}
	addr, err := netip.ParseAddr(host)
	if err != nil || !publicAddress(addr) {
		return fmt.Errorf("egress to %s refused: not a public address", host)
	}
	return nil
}

func (p *egressProxy) session(r *http.Request) (*egressSession, error) {
	auth := r.Header.Get("Proxy-Authorization")
	raw, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(auth, "Basic "))
	if !strings.HasPrefix(auth, "Basic ") || err != nil {
		return nil, errors.New("proxy authentication required")
	}
	workspace, secret, ok := strings.Cut(string(raw), ":")
	if !ok || workspace == "" || secret == "" {
		return nil, errors.New("proxy authentication required")
	}
	digest := sha256.Sum256([]byte(workspace + "\x00" + secret))
	key := hex.EncodeToString(digest[:])
	p.mu.Lock()
	cached := p.sessions[key]
	p.mu.Unlock()
	if cached != nil && time.Since(cached.fetched) < proxySessionTTL {
		return cached, nil
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	found, err := p.source.Session(ctx, workspace, secret)
	if err != nil {
		return nil, err
	}
	found.fetched = time.Now()
	p.mu.Lock()
	if len(p.sessions) > 10_000 {
		p.sessions = map[string]*egressSession{}
	}
	p.sessions[key] = found
	p.mu.Unlock()
	return found, nil
}

func (p *egressProxy) block(session *egressSession, host string, port int, method, path string) {
	if i := strings.IndexAny(path, "?#"); i >= 0 {
		path = path[:i] // never the query: it can carry tokens
	}
	item := blockedItem{Host: host, Port: port, Method: method, Path: path, Phase: session.Phase}
	line, _ := json.Marshal(map[string]any{"event": "egress_blocked", "workspace": session.Workspace, "host": host, "method": method, "phase": session.Phase})
	fmt.Fprintln(p.log, string(line))
	p.mu.Lock()
	if len(p.pending[session]) < proxyMaxPending {
		p.pending[session] = append(p.pending[session], item)
	}
	p.mu.Unlock()
}

// flush sends the refused requests to the platform (called on a timer and at shutdown).
func (p *egressProxy) flush(ctx context.Context) {
	p.mu.Lock()
	batches := p.pending
	p.pending = map[*egressSession][]blockedItem{}
	p.mu.Unlock()
	for session, items := range batches {
		for start := 0; start < len(items); start += 100 {
			_ = p.source.Report(ctx, session, items[start:min(start+100, len(items))])
		}
	}
}

func (p *egressProxy) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	session, err := p.session(r)
	if err != nil {
		w.Header().Set("Proxy-Authenticate", `Basic realm="kubbiai-egress"`)
		http.Error(w, "proxy authentication required", http.StatusProxyAuthRequired)
		return
	}
	if r.Method == http.MethodConnect {
		p.connect(w, r, session)
		return
	}
	// Plain HTTP in absolute form.
	if r.URL.Scheme != "http" || r.URL.Host == "" {
		http.Error(w, "absolute http URL required", http.StatusBadRequest)
		return
	}
	host := r.URL.Hostname()
	if !session.allows(host, r.Method, r.URL.Path) {
		p.block(session, host, portOf(r.URL.Port(), 80), r.Method, r.URL.Path)
		http.Error(w, "blocked by the KubbiAI egress policy: "+host, http.StatusForbidden)
		return
	}
	p.forward(w, r, "http", r.URL.Host)
}

func portOf(value string, fallback int) int {
	if port, err := strconv.Atoi(value); err == nil && port > 0 && port < 65536 {
		return port
	}
	return fallback
}

func (p *egressProxy) forward(w http.ResponseWriter, r *http.Request, scheme, host string) {
	out := r.Clone(r.Context())
	out.URL.Scheme, out.URL.Host, out.Host, out.RequestURI = scheme, host, host, ""
	for _, h := range []string{"Proxy-Authorization", "Proxy-Connection", "Connection", "Keep-Alive", "Te", "Trailer", "Upgrade"} {
		out.Header.Del(h)
	}
	response, err := p.upstream.RoundTrip(out)
	if err != nil {
		http.Error(w, "upstream unavailable", http.StatusBadGateway)
		return
	}
	defer response.Body.Close()
	for key, values := range response.Header {
		for _, value := range values {
			w.Header().Add(key, value)
		}
	}
	w.WriteHeader(response.StatusCode)
	_, _ = io.Copy(w, response.Body)
}

func (p *egressProxy) connect(w http.ResponseWriter, r *http.Request, session *egressSession) {
	host, portText, err := net.SplitHostPort(r.Host)
	if err != nil {
		http.Error(w, "host:port required", http.StatusBadRequest)
		return
	}
	host = strings.ToLower(host)
	if _, err := netip.ParseAddr(host); err == nil || !session.mayReach(host) {
		p.block(session, host, portOf(portText, 443), http.MethodConnect, "")
		http.Error(w, "blocked by the KubbiAI egress policy: "+host, http.StatusForbidden)
		return
	}
	hijacker, ok := w.(http.Hijacker)
	if !ok {
		http.Error(w, "hijack unsupported", http.StatusInternalServerError)
		return
	}
	client, buffered, err := hijacker.Hijack()
	if err != nil {
		return
	}
	defer client.Close()
	if _, err := io.WriteString(client, "HTTP/1.1 200 Connection Established\r\n\r\n"); err != nil {
		return
	}
	var reader io.Reader = client
	if buffered.Reader.Buffered() > 0 {
		reader = io.MultiReader(bytes.NewReader(peek(buffered.Reader)), client)
	}
	conn := tls.Server(&prefixedConn{Conn: client, reader: reader}, &tls.Config{
		MinVersion: tls.VersionTLS12,
		NextProtos: []string{"http/1.1"},
		GetCertificate: func(hello *tls.ClientHelloInfo) (*tls.Certificate, error) {
			return p.certificate(host)
		},
	})
	if err := conn.HandshakeContext(r.Context()); err != nil {
		return
	}
	defer conn.Close()
	target := net.JoinHostPort(host, portText)
	requests := bufio.NewReader(conn)
	for {
		_ = conn.SetReadDeadline(time.Now().Add(2 * time.Minute))
		inner, err := http.ReadRequest(requests)
		if err != nil {
			return
		}
		_ = conn.SetReadDeadline(time.Time{})
		if !session.allows(host, inner.Method, inner.URL.Path) {
			p.block(session, host, portOf(portText, 443), inner.Method, inner.URL.Path)
			_ = plainResponse(conn, http.StatusForbidden, "blocked by the KubbiAI egress policy: "+host+" "+inner.Method+" "+inner.URL.Path)
			return
		}
		out := inner.Clone(r.Context())
		out.URL.Scheme, out.URL.Host, out.Host, out.RequestURI = "https", target, host, ""
		for _, h := range []string{"Proxy-Authorization", "Proxy-Connection", "Connection", "Keep-Alive", "Te", "Trailer", "Upgrade"} {
			out.Header.Del(h)
		}
		response, err := p.upstream.RoundTrip(out)
		if err != nil {
			_ = plainResponse(conn, http.StatusBadGateway, "upstream unavailable")
			return
		}
		// Streamed back as HTTP/1.1 (chunked when the length is unknown): no whole-body buffering.
		response.ProtoMajor, response.ProtoMinor, response.Proto = 1, 1, "HTTP/1.1"
		if response.ContentLength < 0 {
			response.TransferEncoding = []string{"chunked"}
		}
		err = response.Write(conn)
		_ = response.Body.Close()
		if err != nil || inner.Close || response.Close {
			return
		}
	}
}

func peek(r *bufio.Reader) []byte {
	data, _ := r.Peek(r.Buffered())
	return data
}

type prefixedConn struct {
	net.Conn
	reader io.Reader
}

func (c *prefixedConn) Read(b []byte) (int, error) { return c.reader.Read(b) }

func plainResponse(conn net.Conn, status int, text string) error {
	response := &http.Response{
		StatusCode: status, ProtoMajor: 1, ProtoMinor: 1, Close: true,
		Header:        http.Header{"Content-Type": {"text/plain; charset=utf-8"}},
		Body:          io.NopCloser(strings.NewReader(text + "\n")),
		ContentLength: int64(len(text) + 1),
	}
	return response.Write(conn)
}

// certificate: a leaf for this host signed by the proxy's CA, cached.
func (p *egressProxy) certificate(host string) (*tls.Certificate, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if found, ok := p.certs[host]; ok && time.Now().Before(found.Leaf.NotAfter.Add(-time.Hour)) {
		return found, nil
	}
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return nil, err
	}
	serial, _ := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 120))
	template := &x509.Certificate{
		SerialNumber: serial,
		Subject:      pkix.Name{CommonName: host},
		DNSNames:     []string{host},
		NotBefore:    time.Now().Add(-5 * time.Minute),
		NotAfter:     time.Now().Add(proxyCertTTL),
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, template, p.ca, &key.PublicKey, p.caKey)
	if err != nil {
		return nil, err
	}
	leaf, _ := x509.ParseCertificate(der)
	cert := &tls.Certificate{Certificate: [][]byte{der, p.ca.Raw}, PrivateKey: key, Leaf: leaf}
	if len(p.certs) >= proxyMaxCerts {
		p.certs = map[string]*tls.Certificate{}
	}
	p.certs[host] = cert
	return cert, nil
}

// platformSessions asks the platform (code runner token) for workspace sessions and takes reports.
type platformSessions struct {
	origin string
	token  string
	http   *http.Client
}

func (s *platformSessions) post(ctx context.Context, path string, body, out any) error {
	raw, _ := json.Marshal(body)
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, s.origin+path, bytes.NewReader(raw))
	if err != nil {
		return err
	}
	request.Header.Set("Authorization", "Bearer "+s.token)
	request.Header.Set("Content-Type", "application/json")
	response, err := s.http.Do(request)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("platform answered %d", response.StatusCode)
	}
	if out == nil {
		return nil
	}
	return json.NewDecoder(io.LimitReader(response.Body, 2_000_000)).Decode(out)
}

func (s *platformSessions) Session(ctx context.Context, workspace, secret string) (*egressSession, error) {
	var found egressSession
	if err := s.post(ctx, "/kubbi/platform/code-runners/egress/session", map[string]string{"workspace": workspace, "secret": secret}, &found); err != nil {
		return nil, err
	}
	return &found, nil
}

func (s *platformSessions) Report(ctx context.Context, session *egressSession, items []blockedItem) error {
	return s.post(ctx, "/kubbi/platform/code-runners/egress/blocked", map[string]any{"team_id": session.TeamID, "repo": session.Repo, "items": items}, nil)
}

func serveEgressProxy(ctx context.Context, addr, origin, token, caFile, keyFile string, client *http.Client, out io.Writer) error {
	// #nosec G304 -- the operator's --egress-ca-cert/--egress-ca-key flags.
	caPEM, err := os.ReadFile(caFile)
	if err != nil {
		return fmt.Errorf("CA certificate: %w", err)
	}
	// #nosec G304 -- the operator's --egress-ca-cert/--egress-ca-key flags.
	keyPEM, err := os.ReadFile(keyFile)
	if err != nil {
		return fmt.Errorf("CA key: %w", err)
	}
	proxy, err := newEgressProxy(&platformSessions{origin: origin, token: token, http: client}, caPEM, keyPEM, out)
	if err != nil {
		return err
	}
	server := &http.Server{Addr: addr, Handler: proxy, ReadHeaderTimeout: 10 * time.Second}
	go func() {
		ticker := time.NewTicker(proxyReportEvery)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				// ctx is done: the last report and the shutdown get their own deadlines.
				flushCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
				proxy.flush(flushCtx)
				cancel()
				shutdown, stop := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
				_ = server.Shutdown(shutdown)
				stop()
				return
			case <-ticker.C:
				proxy.flush(ctx)
			}
		}
	}()
	fmt.Fprintf(out, "egress proxy on %s\n", addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}
