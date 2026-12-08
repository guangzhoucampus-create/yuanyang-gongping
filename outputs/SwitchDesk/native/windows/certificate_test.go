package main

import (
	"crypto/tls"
	"crypto/x509"
	"os"
	"path/filepath"
	"testing"
)

func TestDeviceCertificateIsUniqueAndStable(t *testing.T) {
	first, second := t.TempDir(), t.TempDir()
	if err := ensureDeviceCertificate(first); err != nil {
		t.Fatal(err)
	}
	original, err := os.ReadFile(filepath.Join(first, "device.crt"))
	if err != nil {
		t.Fatal(err)
	}
	if err = ensureDeviceCertificate(first); err != nil {
		t.Fatal(err)
	}
	stable, _ := os.ReadFile(filepath.Join(first, "device.crt"))
	if string(original) != string(stable) {
		t.Fatal("device identity changed")
	}
	if err = ensureDeviceCertificate(second); err != nil {
		t.Fatal(err)
	}
	other, _ := os.ReadFile(filepath.Join(second, "device.crt"))
	if string(original) == string(other) {
		t.Fatal("device identity reused")
	}
	pair, err := tls.LoadX509KeyPair(filepath.Join(first, "device.crt"), filepath.Join(first, "device.key"))
	if err != nil {
		t.Fatal(err)
	}
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil || leaf.Subject.CommonName != "SwitchDesk device" {
		t.Fatal("invalid certificate")
	}
}
func TestPartialCertificateIsNotSilentlyReplaced(t *testing.T) {
	root := t.TempDir()
	os.WriteFile(filepath.Join(root, "device.key"), []byte("keep me"), 0600)
	if err := ensureDeviceCertificate(root); err == nil {
		t.Fatal("partial identity should fail")
	}
	data, _ := os.ReadFile(filepath.Join(root, "device.key"))
	if string(data) != "keep me" {
		t.Fatal("existing key overwritten")
	}
}
