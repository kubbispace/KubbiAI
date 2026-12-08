package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"strings"
	"time"
)

type piContext struct {
	Data struct {
		Status   string `json:"status"`
		Messages []struct {
			Role string `json:"role"`
			Text string `json:"text"`
		} `json:"messages"`
	} `json:"data"`
}

func (c *client) piChat(ctx context.Context, target connection, session string, input io.Reader) error {
	if session != "" && !regexp.MustCompile(`^[A-Za-z0-9_-]{1,160}$`).MatchString(session) {
		return errors.New("invalid session ID")
	}
	if session == "" {
		var created struct {
			Data struct {
				ID string `json:"id"`
			} `json:"data"`
		}
		if err := c.request(ctx, "POST", target.Server+"/api/session", target.Token, map[string]string{}, &created); err != nil {
			return err
		}
		session = created.Data.ID
	}
	var history piContext
	if err := c.request(ctx, "GET", target.Server+"/api/session/"+session+"/context", target.Token, nil, &history); err != nil {
		return err
	}
	fmt.Fprintln(c.Out, "KubbiAI · Pi Durable · session "+safe(session))
	fmt.Fprintln(c.Out, "Type a message; /exit closes the client, /interrupt stops the current turn.")
	fmt.Fprintln(c.Out, "Write actions wait for approval: /approvals lists them, /approve <id> or /reject <id> decides.")
	for _, m := range history.Data.Messages {
		fmt.Fprintf(c.Out, "%s: %s\n", safe(m.Role), safe(m.Text))
	}
	if history.Data.Status == "running" {
		if err := c.piFollow(ctx, target, session); err != nil {
			return err
		}
	}
	scanner := bufio.NewScanner(input)
	scanner.Buffer(make([]byte, 8192), 32768)
	for {
		fmt.Fprint(c.Out, "\nYou > ")
		if !scanner.Scan() {
			return scanner.Err()
		}
		message := strings.TrimSpace(scanner.Text())
		if message == "/exit" || message == "/quit" {
			return nil
		}
		if message == "" {
			continue
		}
		if message == "/approvals" {
			if err := c.listApprovals(ctx, target); err != nil {
				fmt.Fprintln(c.Out, "Could not list approvals: "+safe(err.Error()))
			}
			continue
		}
		if verb, id, ok := strings.Cut(message, " "); ok && (verb == "/approve" || verb == "/reject") {
			if !jobID.MatchString(id) {
				fmt.Fprintln(c.Out, "Provide the job ID: "+verb+" <id>")
				continue
			}
			decision, said := "approve", "Approved"
			if verb == "/reject" {
				decision, said = "reject", "Rejected"
			}
			// Only this session (the operator's ticket) can decide; the agent's tools cannot.
			if err := c.request(ctx, "POST", target.Server+"/kubbi/approvals/"+id, target.Token,
				map[string]string{"decision": decision}, nil); err != nil {
				fmt.Fprintln(c.Out, "Could not record decision: "+safe(err.Error()))
				continue
			}
			message = said + " job " + id + ". Follow up using the job tool."
		}
		if message == "/interrupt" {
			if err := c.request(ctx, "POST", target.Server+"/api/session/"+session+"/interrupt", target.Token, map[string]string{}, nil); err != nil {
				return err
			}
			continue
		}
		if len([]rune(message)) > 8000 {
			fmt.Fprintln(c.Out, "Messages are limited to 8000 characters.")
			continue
		}
		if err := c.request(ctx, "POST", target.Server+"/api/session/"+session+"/prompt", target.Token, map[string]string{"text": message, "id": randomString()}, nil); err != nil {
			return err
		}
		if err := c.piFollow(ctx, target, session); err != nil {
			return err
		}
		// A gateway without approvals (older release) is not a reason to end the chat.
		_ = c.listApprovals(ctx, target)
	}
}

var jobID = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

// listApprovals shows pending zone changes waiting for this operator's decision.
func (c *client) listApprovals(ctx context.Context, target connection) error {
	var pending struct {
		Data []struct {
			ID      string `json:"id"`
			Request struct {
				Parameters struct {
					Module     string          `json:"module"`
					Function   string          `json:"function"`
					Parameters json.RawMessage `json:"parameters"`
				} `json:"parameters"`
			} `json:"request"`
		} `json:"data"`
	}
	if err := c.request(ctx, "GET", target.Server+"/kubbi/approvals", target.Token, nil, &pending); err != nil {
		return err
	}
	for _, job := range pending.Data {
		call := job.Request.Parameters
		fmt.Fprintf(c.Out, "\nAwaiting approval: %s.%s %s\n  /approve %s  or  /reject %s\n",
			safe(call.Module), safe(call.Function), safe(string(call.Parameters)), safe(job.ID), safe(job.ID))
	}
	return nil
}

func (c *client) piFollow(ctx context.Context, target connection, session string) error {
	// Streaming has its own timeout; the control client keeps its short deadline.
	streamClient := *c.HTTP
	streamClient.Timeout = 0
	signalCtx, stopSignal := signal.NotifyContext(ctx, os.Interrupt)
	defer stopSignal()
	runCtx, cancel := context.WithTimeout(signalCtx, 15*time.Minute)
	defer cancel()
	defer func() {
		if signalCtx.Err() != nil {
			cancelCtx, stop := context.WithTimeout(context.Background(), 3*time.Second)
			defer stop()
			_ = c.request(cancelCtx, "POST", target.Server+"/api/session/"+session+"/interrupt", target.Token, map[string]string{}, nil)
		}
	}()
	req, err := http.NewRequestWithContext(runCtx, "GET", target.Server+"/api/event?session="+url.QueryEscape(session), nil)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+target.Token)
	req.Header.Set("Accept", "text/event-stream")
	response, err := streamClient.Do(req)
	if err != nil {
		return errors.New("event stream unavailable; resume the session by ID")
	}
	defer response.Body.Close()
	if response.StatusCode != 200 {
		return fmt.Errorf("event stream returned HTTP %d", response.StatusCode)
	}
	scanner := bufio.NewScanner(response.Body)
	scanner.Buffer(make([]byte, 8192), 2_000_000)
	printed := ""
	for scanner.Scan() {
		line := scanner.Text()
		if !strings.HasPrefix(line, "data: ") {
			continue
		}
		var event struct {
			Type     string `json:"type"`
			Text     string `json:"text"`
			Tool     string `json:"tool"`
			Name     string `json:"name"`
			Status   string `json:"status"`
			Partial  string `json:"partial"`
			Messages []struct {
				Role string `json:"role"`
				Text string `json:"text"`
			} `json:"messages"`
		}
		if json.Unmarshal([]byte(strings.TrimPrefix(line, "data: ")), &event) != nil {
			return errors.New("invalid event payload")
		}
		switch event.Type {
		case "text_delta":
			fmt.Fprint(c.Out, safe(event.Text))
			printed += event.Text
		case "text_replace":
			if strings.HasPrefix(event.Text, printed) {
				fmt.Fprint(c.Out, safe(strings.TrimPrefix(event.Text, printed)))
			} else if event.Text != "" {
				fmt.Fprint(c.Out, "\n"+safe(event.Text))
			}
			printed = event.Text
		case "tool_start":
			fmt.Fprintln(c.Out, "\n[tool: "+safe(event.Tool)+"]")
			printed = ""
		case "snapshot":
			if event.Status != "running" {
				for i := len(event.Messages) - 1; i >= 0; i-- {
					if event.Messages[i].Role == "assistant" {
						fmt.Fprintln(c.Out, safe(event.Messages[i].Text))
						break
					}
				}
				return nil
			}
			if event.Partial != "" {
				fmt.Fprint(c.Out, safe(event.Partial))
				printed = event.Partial
			}
		case "status":
			if event.Status != "running" {
				fmt.Fprintln(c.Out)
				if event.Status == "error" {
					return errors.New("run did not complete; check session history")
				}
				return nil
			}
		}
	}
	if scanner.Err() != nil {
		return errors.New("stream interrupted; resume with --session " + safe(session))
	}
	return errors.New("stream closed; resume with --session " + safe(session))
}
