//go:build windows && amd64

package main

import "unsafe"

// Fail the cross-build if a Win32 structure has the wrong x64 layout.
// Both array bounds must be nonnegative, so each pair enforces equality.
var _ [80 - int(unsafe.Sizeof(windowClass{}))]byte
var _ [int(unsafe.Sizeof(windowClass{})) - 80]byte
var _ [976 - int(unsafe.Sizeof(notifyIcon{}))]byte
var _ [int(unsafe.Sizeof(notifyIcon{})) - 976]byte
var _ [48 - int(unsafe.Sizeof(message{}))]byte
var _ [int(unsafe.Sizeof(message{})) - 48]byte
