//go:build !windows

package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"os/exec"
	"syscall"

	"golang.org/x/sys/unix"
)

// processSandbox runs the job as a plain process, for the cluster's runner pods only: the pod is the
// sandbox (non-root, read-only root, no capabilities, egress only to the platform). Each job gets
// its own process group, killed whole on timeout, and shell limits on memory and file size.
type processSandbox struct{}

func newProcessSandbox() (sandbox, error) {
	if _, err := exec.LookPath("bash"); err != nil {
		return nil, fmt.Errorf("bash not found: %w", err)
	}
	return processSandbox{}, nil
}

func (processSandbox) Isolation() string                        { return "process" }
func (processSandbox) Runtime() string                          { return "process" }
func (processSandbox) Prepare(context.Context, io.Writer) error { return nil }

func (p processSandbox) Run(job codeJob, dir string) codeResult {
	program := "exec python3 main.py"
	if job.Language == "bash" {
		program = "exec bash main.sh"
	}
	// Processes are capped by the pod (pids limit): `ulimit -u` counts all of the user's processes.
	limits := "ulimit -v 1048576; ulimit -f 102400; "
	// #nosec G204 -- fixed shell text; the job's code is a file argument, not part of the command line.
	cmd := exec.Command("bash", "-c", limits+program)
	cmd.Dir = dir
	cmd.Env = []string{"PATH=/usr/local/bin:/usr/bin:/bin", "HOME=" + dir, "LANG=C.UTF-8", "PYTHONDONTWRITEBYTECODE=1"}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	return withOutputs(dir, job, execute(cmd, job, func() {
		if cmd.Process != nil {
			_ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		}
	}))
}

func (processSandbox) Cleanup(dir string) { _ = os.RemoveAll(dir) }

// readOutputs reads the regular files directly in dir, never following a link: the code may have
// replaced ./saida or a file in it with a link to anything on this machine.
func readOutputs(dir string, limit, total int) ([]outFile, []string) {
	fd, err := unix.Open(dir, unix.O_RDONLY|unix.O_DIRECTORY|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
	if err != nil {
		return nil, nil // no ./saida (or it is not a real directory): nothing to return
	}
	folder := os.NewFile(uintptr(fd), dir)
	defer folder.Close()
	names, err := folder.Readdirnames(256)
	if err != nil && len(names) == 0 {
		return nil, nil
	}
	var files []outFile
	var notes []string
	used := 0
	for _, name := range names {
		if !outputName.MatchString(name) {
			notes = append(notes, "skipped file: invalid name")
			continue
		}
		if len(files) >= limit {
			notes = append(notes, "skipped file: "+name+" (file count limit)")
			continue
		}
		file, err := unix.Openat(fd, name, unix.O_RDONLY|unix.O_NOFOLLOW|unix.O_CLOEXEC|unix.O_NONBLOCK, 0)
		if err != nil {
			notes = append(notes, "skipped file: "+name)
			continue
		}
		var info unix.Stat_t
		if unix.Fstat(file, &info) != nil || info.Mode&unix.S_IFMT != unix.S_IFREG || used+int(info.Size) > total {
			_ = unix.Close(file)
			notes = append(notes, "skipped file: "+name+" (not a regular file or exceeds limit)")
			continue
		}
		reader := os.NewFile(uintptr(file), name)
		content, err := io.ReadAll(io.LimitReader(reader, int64(total-used)+1))
		_ = reader.Close()
		if err != nil || used+len(content) > total {
			notes = append(notes, "skipped file: "+name)
			continue
		}
		used += len(content)
		files = append(files, outFile{Name: name, Content: content})
	}
	return files, notes
}
