//go:build windows

package main

import "os/exec"

// Task workspaces run in Linux pods; on Windows the process alone is killed.
func setProcessGroup(*exec.Cmd) {}

func killProcessGroup(cmd *exec.Cmd) {
	if cmd.Process != nil {
		_ = cmd.Process.Kill()
	}
}
