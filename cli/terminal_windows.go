package main

import (
	"context"
	"os"
	"os/exec"
	"os/signal"
)

func runTerminal(ctx context.Context, cmd *exec.Cmd) error {
	// CTRL+C is delivered to the shared Windows console; preserve it for the TUI.
	signals := make(chan os.Signal, 2)
	signal.Notify(signals, os.Interrupt)
	defer signal.Stop(signals)
	if err := cmd.Start(); err != nil {
		return err
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	for {
		select {
		case err := <-done:
			return err
		case <-signals:
		case <-ctx.Done():
			_ = cmd.Process.Kill()
			return <-done
		}
	}
}
