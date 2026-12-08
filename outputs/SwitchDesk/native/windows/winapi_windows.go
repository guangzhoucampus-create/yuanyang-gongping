//go:build windows

package main

import (
	"fmt"
	"os/exec"
	"syscall"
	"unsafe"
)

var (
	user32         = syscall.NewLazyDLL("user32.dll")
	kernel32       = syscall.NewLazyDLL("kernel32.dll")
	shell32        = syscall.NewLazyDLL("shell32.dll")
	defWindowProc  = user32.NewProc("DefWindowProcW")
	postMessage    = user32.NewProc("PostMessageW")
	setWindowText  = user32.NewProc("SetWindowTextW")
	sendMessage    = user32.NewProc("SendMessageW")
	createWindow   = user32.NewProc("CreateWindowExW")
	loadIcon       = user32.NewProc("LoadIconW")
	shellNotify    = shell32.NewProc("Shell_NotifyIconW")
	windowCallback uintptr
)

type point struct{ X, Y int32 }
type message struct {
	Window         uintptr
	Msg            uint32
	WParam, LParam uintptr
	Time           uint32
	Point          point
	Private        uint32
}
type windowClass struct {
	Size, Style                        uint32
	Procedure                          uintptr
	ClassExtra, WindowExtra            int32
	Instance, Icon, Cursor, Background uintptr
	Menu, Name                         *uint16
	SmallIcon                          uintptr
}
type notifyIcon struct {
	Size                uint32
	Window              uintptr
	ID, Flags, Callback uint32
	Icon                uintptr
	Tip                 [128]uint16
	State, StateMask    uint32
	Info                [256]uint16
	Version             uint32
	InfoTitle           [64]uint16
	InfoFlags           uint32
	GUID                [16]byte
	Balloon             uintptr
}

func wide(s string) *uint16 { p, _ := syscall.UTF16PtrFromString(s); return p }
func info(title, text string) {
	user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(wide(text))), uintptr(unsafe.Pointer(wide(title))), 0x40)
}
func question(title, text string) bool {
	r, _, _ := user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(wide(text))), uintptr(unsafe.Pointer(wide(title))), 0x24)
	return r == 6
}
func fail(err error) {
	user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(wide(err.Error()))), uintptr(unsafe.Pointer(wide("鸳鸯共屏 SwitchDesk"))), 0x10)
}
func hide(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
}
func openItem(target string) error {
	r, _, _ := shell32.NewProc("ShellExecuteW").Call(0, uintptr(unsafe.Pointer(wide("open"))), uintptr(unsafe.Pointer(wide(target))), 0, 0, 1)
	if r <= 32 {
		return fmt.Errorf("无法打开 %s（错误 %d）", target, r)
	}
	return nil
}
func moduleHandle() uintptr { r, _, _ := kernel32.NewProc("GetModuleHandleW").Call(0); return r }
func registerClass(name string, callback func(uintptr, uint32, uintptr, uintptr) uintptr) (uintptr, error) {
	windowCallback = syscall.NewCallback(callback)
	icon := applicationIcon()
	cursor, _, _ := user32.NewProc("LoadCursorW").Call(0, 32512)
	cls := windowClass{Procedure: windowCallback, Instance: moduleHandle(), Name: wide(name), Icon: icon, SmallIcon: icon, Cursor: cursor, Background: 6}
	cls.Size = uint32(unsafe.Sizeof(cls))
	result, _, err := user32.NewProc("RegisterClassExW").Call(uintptr(unsafe.Pointer(&cls)))
	if result == 0 {
		return 0, err
	}
	return cls.Instance, nil
}
func loopMessages() {
	var msg message
	for {
		r, _, _ := user32.NewProc("GetMessageW").Call(uintptr(unsafe.Pointer(&msg)), 0, 0, 0)
		if int32(r) <= 0 {
			return
		}
		user32.NewProc("TranslateMessage").Call(uintptr(unsafe.Pointer(&msg)))
		user32.NewProc("DispatchMessageW").Call(uintptr(unsafe.Pointer(&msg)))
	}
}
func createControl(class, text string, parent uintptr, id, x, y, width, height int, style uintptr) uintptr {
	hwnd, _, _ := createWindow.Call(0, uintptr(unsafe.Pointer(wide(class))), uintptr(unsafe.Pointer(wide(text))), 0x50000000|style,
		uintptr(x), uintptr(y), uintptr(width), uintptr(height), parent, uintptr(id), moduleHandle(), 0)
	font, _, _ := syscall.NewLazyDLL("gdi32.dll").NewProc("GetStockObject").Call(17)
	sendMessage.Call(hwnd, 0x30, font, 1)
	return hwnd
}

func applicationIcon() uintptr {
	icon, _, _ := loadIcon.Call(moduleHandle(), 1)
	if icon == 0 {
		icon, _, _ = loadIcon.Call(0, 32512)
	}
	return icon
}
