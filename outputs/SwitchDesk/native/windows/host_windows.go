//go:build windows

package main

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

type instance struct {
	URL     string `json:"url"`
	PID     int    `json:"pid"`
	Version string `json:"version"`
}

var service *exec.Cmd
var serviceDone = make(chan error, 1)
var currentURL string
var shutdownOnce sync.Once
var trayWindow uintptr
var tray notifyIcon
var backendURL = regexp.MustCompile(`http://127\.0\.0\.1:\d+/#[-_A-Za-z0-9]+`)

func dataPath() string    { return filepath.Join(os.Getenv("LOCALAPPDATA"), "SwitchDesk") }
func installPath() string { return filepath.Join(os.Getenv("LOCALAPPDATA"), "Programs", "SwitchDesk") }
func controlURL(raw string) (string, string, error) {
	parsed, err := url.Parse(raw)
	if err != nil || parsed.Scheme != "http" || parsed.Hostname() != "127.0.0.1" || parsed.Port() == "" || parsed.Path != "/" || parsed.RawQuery != "" || parsed.User != nil || len(parsed.Fragment) < 32 {
		return "", "", fmt.Errorf("无效的本机控制台地址")
	}
	for _, ch := range parsed.Fragment {
		if !(ch >= 'A' && ch <= 'Z' || ch >= 'a' && ch <= 'z' || ch >= '0' && ch <= '9' || ch == '_' || ch == '-') {
			return "", "", fmt.Errorf("无效控制台令牌")
		}
	}
	token := parsed.Fragment
	parsed.Fragment = ""
	return strings.TrimSuffix(parsed.String(), "/"), token, nil
}
func localRequest(raw, path string) ([]byte, error) {
	base, token, err := controlURL(raw)
	if err != nil {
		return nil, err
	}
	method := "POST"
	if path == "/api/state" {
		method = "GET"
	}
	request, err := http.NewRequest(method, base+path, strings.NewReader("{}"))
	if err != nil {
		return nil, err
	}
	request.Header.Set("X-SwitchDesk-UI", token)
	request.Header.Set("Content-Type", "application/json")
	client := &http.Client{Timeout: 4 * time.Second, Transport: &http.Transport{Proxy: nil}}
	defer client.CloseIdleConnections()
	response, err := client.Do(request)
	if err != nil {
		return nil, err
	}
	defer response.Body.Close()
	body, err := io.ReadAll(io.LimitReader(response.Body, 1024*1024))
	if response.StatusCode != 200 {
		return nil, fmt.Errorf("本机服务未接受请求：%d", response.StatusCode)
	}
	return body, err
}
func readInstance() (instance, error) {
	var value instance
	data, err := os.ReadFile(filepath.Join(dataPath(), "running.json"))
	if err != nil {
		return value, err
	}
	err = json.Unmarshal(data, &value)
	if err == nil {
		_, _, err = controlURL(value.URL)
	}
	return value, err
}
func saveInstance(raw string) error {
	data, _ := json.Marshal(instance{URL: raw, PID: os.Getpid(), Version: version})
	return os.WriteFile(filepath.Join(dataPath(), "running.json"), data, 0600)
}
func openConsole(raw string) error {
	if _, _, err := controlURL(raw); err != nil {
		return err
	}
	for _, env := range []string{"PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"} {
		base := os.Getenv(env)
		if base == "" {
			continue
		}
		edge := filepath.Join(base, "Microsoft", "Edge", "Application", "msedge.exe")
		if _, err := os.Stat(edge); err == nil {
			cmd := exec.Command(edge, "--app="+raw, "--window-size=1240,900")
			if err = cmd.Start(); err == nil {
				go cmd.Wait()
				return nil
			}
		}
	}
	return openItem(raw)
}
func singleInstance() (uintptr, bool, error) {
	handle, _, err := kernel32.NewProc("CreateMutexW").Call(0, 0, uintptr(unsafe.Pointer(wide("Local\\SwitchDeskHost"))))
	if handle == 0 {
		return 0, false, err
	}
	return handle, err == syscall.Errno(183), nil
}
func stopRunning() error {
	active, err := readInstance()
	if err != nil {
		return nil
	}
	if _, err = localRequest(active.URL, "/api/state"); err != nil {
		return nil
	}
	if _, err = localRequest(active.URL, "/api/quit"); err != nil {
		return err
	}
	deadline := time.Now().Add(8 * time.Second)
	for time.Now().Before(deadline) {
		if _, e := localRequest(active.URL, "/api/state"); e != nil {
			return nil
		}
		time.Sleep(150 * time.Millisecond)
	}
	return fmt.Errorf("后台尚未退出。请先通过托盘退出鸳鸯共屏后重试")
}
func startBackend() error {
	executable, err := os.Executable()
	if err != nil {
		return err
	}
	root := filepath.Dir(executable)
	if err = ensureDeviceCertificate(dataPath()); err != nil {
		return err
	}
	logs := filepath.Join(dataPath(), "Logs")
	if err = os.MkdirAll(logs, 0700); err != nil {
		return err
	}
	logFile, err := os.OpenFile(filepath.Join(logs, "startup.log"), os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	python := filepath.Join(root, "runtime", "python.exe")
	if _, err = os.Stat(python); err != nil {
		logFile.Close()
		return fmt.Errorf("运行环境缺失，请重新安装。%w", err)
	}
	service = exec.Command(python, "-u", "-m", "switchdesk", "--home", dataPath(), "--ui-port", "0", "--no-browser")
	service.Dir = filepath.Join(root, "app")
	service.Env = append(os.Environ(), "PYTHONUTF8=1", "PYTHONIOENCODING=utf-8")
	hide(service)
	stdout, err := service.StdoutPipe()
	if err != nil {
		logFile.Close()
		return err
	}
	service.Stderr = logFile
	if err = service.Start(); err != nil {
		logFile.Close()
		return err
	}
	ready := make(chan string, 1)
	go func() {
		scanner := bufio.NewScanner(stdout)
		for scanner.Scan() {
			line := scanner.Text()
			if raw := backendURL.FindString(line); raw != "" {
				select {
				case ready <- raw:
				default:
				}
				line = backendURL.ReplaceAllString(line, "[private local console]")
			}
			fmt.Fprintln(logFile, line)
		}
	}()
	go func() { err := service.Wait(); logFile.Close(); serviceDone <- err; close(serviceDone) }()
	select {
	case raw := <-ready:
		if _, err = localRequest(raw, "/api/state"); err != nil {
			return fmt.Errorf("服务已启动但健康检查失败：%w", err)
		}
		currentURL = raw
		if err = saveInstance(raw); err != nil {
			return err
		}
		return nil
	case <-serviceDone:
		return fmt.Errorf("后台启动失败。请查看 %s", filepath.Join(logs, "startup.log"))
	case <-time.After(25 * time.Second):
		service.Process.Kill()
		return fmt.Errorf("启动超时。请查看 %s", filepath.Join(logs, "startup.log"))
	}
}
func quitBackend() {
	shutdownOnce.Do(func() {
		if currentURL != "" {
			localRequest(currentURL, "/api/quit")
		}
		if service != nil && service.Process != nil {
			select {
			case <-serviceDone:
			case <-time.After(5 * time.Second):
				service.Process.Kill()
			}
		}
		os.Remove(filepath.Join(dataPath(), "running.json"))
	})
}
func runDiagnostics() error {
	if currentURL != "" {
		if _, err := localRequest(currentURL, "/api/diagnostics"); err == nil {
			return openItem(filepath.Join(dataPath(), "Diagnostics"))
		}
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	context, cancel := context.WithTimeout(context.Background(), 25*time.Second)
	defer cancel()
	directory := filepath.Join(dataPath(), "Diagnostics")
	cmd := exec.CommandContext(context, filepath.Join(filepath.Dir(exe), "runtime", "python.exe"), "-u", "-m", "switchdesk.wincheck", "--directory", directory)
	cmd.Dir = filepath.Join(filepath.Dir(exe), "app")
	cmd.Env = append(os.Environ(), "PYTHONUTF8=1")
	hide(cmd)
	output, runErr := cmd.CombinedOutput()
	if runErr != nil {
		os.MkdirAll(directory, 0700)
		os.WriteFile(filepath.Join(directory, "diagnostics-error.txt"), output, 0600)
		openItem(directory)
		return fmt.Errorf("诊断发现问题，报告已保存在 %s", directory)
	}
	return openItem(directory)
}
func trayMenu(window uintptr) {
	menu, _, _ := user32.NewProc("CreatePopupMenu").Call()
	defer user32.NewProc("DestroyMenu").Call(menu)
	for i, label := range []string{"打开鸳鸯共屏控制台", "停止键鼠共享", "生成诊断报告", "打开日志目录", "退出鸳鸯共屏"} {
		user32.NewProc("AppendMenuW").Call(menu, 0, uintptr(i+1), uintptr(unsafe.Pointer(wide(label))))
	}
	var p point
	user32.NewProc("GetCursorPos").Call(uintptr(unsafe.Pointer(&p)))
	user32.NewProc("SetForegroundWindow").Call(window)
	command, _, _ := user32.NewProc("TrackPopupMenu").Call(menu, 0x100|2, uintptr(p.X), uintptr(p.Y), 0, window, 0)
	switch command {
	case 1:
		go func() {
			if err := openConsole(currentURL); err != nil {
				fail(err)
			}
		}()
	case 2:
		go func() {
			if _, err := localRequest(currentURL, "/api/stop"); err != nil {
				fail(err)
			}
		}()
	case 3:
		go func() {
			if err := runDiagnostics(); err != nil {
				fail(err)
			}
		}()
	case 4:
		openItem(filepath.Join(dataPath(), "Logs"))
	case 5:
		postMessage.Call(window, 0x10, 0, 0)
	}
	postMessage.Call(window, 0, 0, 0)
}
func runTray() error {
	instance, err := registerClass("SwitchDesk.Tray.v2", func(window uintptr, msg uint32, w, l uintptr) uintptr {
		switch msg {
		case 0x8001:
			switch uint32(l) & 0xFFFF {
			case 0x203:
				go openConsole(currentURL)
			case 0x205, 0x7B:
				trayMenu(window)
			}
			return 0
		case 0x10:
			quitBackend()
			shellNotify.Call(2, uintptr(unsafe.Pointer(&tray)))
			user32.NewProc("DestroyWindow").Call(window)
			return 0
		case 0x2:
			user32.NewProc("PostQuitMessage").Call(0)
			return 0
		case 0x11:
			go quitBackend()
			return 1
		}
		returnValue, _, _ := defWindowProc.Call(window, uintptr(msg), w, l)
		return returnValue
	})
	if err != nil {
		return err
	}
	window, _, err := createWindow.Call(0, uintptr(unsafe.Pointer(wide("SwitchDesk.Tray.v2"))), uintptr(unsafe.Pointer(wide("鸳鸯共屏 SwitchDesk"))), 0, 0, 0, 0, 0, 0, 0, instance, 0)
	if window == 0 {
		return err
	}
	trayWindow = window
	icon := applicationIcon()
	tray = notifyIcon{Window: window, ID: 1, Flags: 1 | 2 | 4, Callback: 0x8001, Icon: icon}
	tray.Size = uint32(unsafe.Sizeof(tray))
	copy(tray.Tip[:], syscall.StringToUTF16("鸳鸯共屏 SwitchDesk · 双击打开，右键退出"))
	added, _, _ := shellNotify.Call(0, uintptr(unsafe.Pointer(&tray)))
	if added == 0 {
		return fmt.Errorf("无法创建系统托盘图标")
	}
	tray.Version = 4
	shellNotify.Call(4, uintptr(unsafe.Pointer(&tray)))
	go func() { <-serviceDone; postMessage.Call(window, 0x10, 0, 0) }()
	if err = openConsole(currentURL); err != nil {
		fail(err)
	}
	loopMessages()
	return nil
}
