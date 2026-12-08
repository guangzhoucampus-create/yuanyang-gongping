package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

type Manifest struct {
	Version string            `json:"version"`
	Files   map[string]string `json:"files"`
}

func safeArchivePath(root, name string) (string, error) {
	if name == "" || strings.Contains(name, "\\") || strings.Contains(name, ":") || strings.ContainsRune(name, 0) || strings.HasPrefix(name, "/") {
		return "", fmt.Errorf("invalid archive path: %q", name)
	}
	for _, part := range strings.Split(name, "/") {
		if part == ".." || part == "." || part == "" {
			return "", fmt.Errorf("invalid path segment")
		}
	}
	path := filepath.Join(root, filepath.FromSlash(name))
	relative, err := filepath.Rel(root, path)
	if err != nil || relative == ".." || strings.HasPrefix(relative, ".."+string(os.PathSeparator)) {
		return "", fmt.Errorf("archive path escapes destination")
	}
	return path, nil
}

func extractVerified(payload []byte, root string, progress func(int, string)) error {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	var manifest Manifest
	for _, entry := range archive.File {
		if entry.Name == "manifest.json" {
			if entry.UncompressedSize64 > 2*1024*1024 {
				return fmt.Errorf("manifest too large")
			}
			input, e := entry.Open()
			if e != nil {
				return e
			}
			data, e := io.ReadAll(io.LimitReader(input, 2*1024*1024))
			input.Close()
			if e != nil {
				return e
			}
			if e = json.Unmarshal(data, &manifest); e != nil {
				return e
			}
			break
		}
	}
	if manifest.Version != version || len(manifest.Files) == 0 {
		return fmt.Errorf("安装包清单不匹配")
	}
	seen := map[string]bool{}
	var total uint64
	for i, entry := range archive.File {
		if entry.Name == "manifest.json" {
			continue
		}
		destination, e := safeArchivePath(root, entry.Name)
		if e != nil {
			return e
		}
		expected, ok := manifest.Files[entry.Name]
		if !ok || seen[strings.ToLower(entry.Name)] || len(expected) != 64 {
			return fmt.Errorf("文件清单不完整或含重复项：%s", entry.Name)
		}
		if entry.Mode()&os.ModeSymlink != 0 || entry.FileInfo().IsDir() {
			return fmt.Errorf("不允许归档链接或目录条目")
		}
		total += entry.UncompressedSize64
		if total > 256*1024*1024 {
			return fmt.Errorf("安装内容超出大小限制")
		}
		if e = os.MkdirAll(filepath.Dir(destination), 0755); e != nil {
			return e
		}
		source, e := entry.Open()
		if e != nil {
			return e
		}
		output, e := os.OpenFile(destination, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0644)
		if e != nil {
			source.Close()
			return e
		}
		digest := sha256.New()
		_, e = io.Copy(io.MultiWriter(output, digest), source)
		source.Close()
		closeErr := output.Close()
		if e != nil {
			return e
		}
		if closeErr != nil {
			return closeErr
		}
		if hex.EncodeToString(digest.Sum(nil)) != expected {
			return fmt.Errorf("文件校验失败：%s", entry.Name)
		}
		seen[strings.ToLower(entry.Name)] = true
		if progress != nil {
			progress((i+1)*100/len(archive.File), entry.Name)
		}
	}
	if len(seen) != len(manifest.Files) {
		return fmt.Errorf("清单中的文件缺失")
	}
	return nil
}
