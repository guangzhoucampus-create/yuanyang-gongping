package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func testPayload(files map[string]string, badHash bool) []byte {
	var buf bytes.Buffer
	archive := zip.NewWriter(&buf)
	manifest := Manifest{Version: version, Files: map[string]string{}}
	for name, content := range files {
		hash := sha256.Sum256([]byte(content))
		manifest.Files[name] = hex.EncodeToString(hash[:])
		if badHash {
			manifest.Files[name] = "0000000000000000000000000000000000000000000000000000000000000000"
		}
		entry, _ := archive.Create(name)
		entry.Write([]byte(content))
	}
	data, _ := json.Marshal(manifest)
	entry, _ := archive.Create("manifest.json")
	entry.Write(data)
	archive.Close()
	return buf.Bytes()
}
func TestVerifiedInstallExtraction(t *testing.T) {
	root := t.TempDir()
	payload := testPayload(map[string]string{"app/说明.txt": "你好", "runtime/python.exe": "fixture"}, false)
	if err := extractVerified(payload, root, nil); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(filepath.Join(root, "app", "说明.txt"))
	if string(data) != "你好" {
		t.Fatal("wrong extraction")
	}
}
func TestInstallerRejectsTampering(t *testing.T) {
	if err := extractVerified(testPayload(map[string]string{"app/file": "tampered"}, true), t.TempDir(), nil); err == nil {
		t.Fatal("hash mismatch accepted")
	}
}
func TestInstallerRejectsTraversal(t *testing.T) {
	for _, name := range []string{"../escape", "/absolute", "a/../../bad", "a\\bad", "C:/bad", "a//bad"} {
		if _, err := safeArchivePath(t.TempDir(), name); err == nil {
			t.Fatalf("accepted %s", name)
		}
	}
}
func TestInstallerDoesNotOverwriteStagedFile(t *testing.T) {
	root := t.TempDir()
	os.WriteFile(filepath.Join(root, "keep"), []byte("original"), 0600)
	if err := extractVerified(testPayload(map[string]string{"keep": "replacement"}, false), root, nil); err == nil {
		t.Fatal("existing file overwritten")
	}
	data, _ := os.ReadFile(filepath.Join(root, "keep"))
	if string(data) != "original" {
		t.Fatal("existing data changed")
	}
}
