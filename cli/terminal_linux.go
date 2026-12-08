package main

import (
	"context"
	"os"
	"os/exec"
	"os/signal"
	"syscall"
)

func runTerminal(ctx context.Context, cmd *exec.Cmd) error {
	// The child inherits the terminal and foreground process group, including SIGINT.
	signals := make(chan os.Signal, 2)
	signal.Notify(signals, os.Interrupt, syscall.SIGTERM)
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
		case sig := <-signals:
			if sig != os.Interrupt {
				_ = cmd.Process.Signal(sig)
			}
		case <-ctx.Done():
			_ = cmd.Process.Signal(syscall.SIGTERM)
			return <-done
		}
	}
}
