//go:build windows

package main

import (
	"errors"
	"io"
	"os"
	"path/filepath"
)

// The cluster's process isolation exists only on Linux pods; on Windows the runner uses a container.
func newProcessSandbox() (sandbox, error) {
	return nil, errors.New("--isolation process is not supported on Windows; use container")
}

// readOutputs reads the regular files directly in dir; links and anything else are skipped.
func readOutputs(dir string, limit, total int) ([]outFile, []string) {
	info, err := os.Lstat(dir)
	if err != nil || !info.IsDir() {
		return nil, nil
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, nil
	}
	var files []outFile
	var notes []string
	used := 0
	for _, entry := range entries {
		name := entry.Name()
		path := filepath.Join(dir, name)
		stat, err := os.Lstat(path)
		if err != nil || !stat.Mode().IsRegular() || !outputName.MatchString(name) || len(files) >= limit ||
			used+int(stat.Size()) > total {
			notes = append(notes, "skipped file: "+name)
			continue
		}
		file, err := os.Open(path) // #nosec G304 -- a regular file checked with Lstat in the job dir
		if err != nil {
			continue
		}
		content, err := io.ReadAll(io.LimitReader(file, int64(total-used)+1))
		_ = file.Close()
		if err != nil || used+len(content) > total {
			continue
		}
		used += len(content)
		files = append(files, outFile{Name: name, Content: content})
	}
	return files, notes
}
