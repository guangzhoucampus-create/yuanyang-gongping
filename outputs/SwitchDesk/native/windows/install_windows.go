//go:build windows

package main

import (
	"encoding/base64"
	"encoding/binary"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unicode/utf16"
	"unsafe"
)

var progressWindow, statusLabel, progressBar, installButton uintptr
var installCompleted, installBusy bool
var installDone = make(chan error, 1)

func powershell(script string, env []string) error {
	words := utf16.Encode([]rune(script))
	data := make([]byte, len(words)*2)
	for i, value := range words {
		binary.LittleEndian.PutUint16(data[i*2:], value)
	}
	cmd := exec.Command("powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.StdEncoding.EncodeToString(data))
	cmd.Env = append(os.Environ(), env...)
	hide(cmd)
	output, err := cmd.CombinedOutput()
	if err != nil {
		return fmt.Errorf("Windows 快捷方式/卸载登记未完成：%w；%s", err, string(output))
	}
	return nil
}
func addShortcutsAndRegistry(root string) error {
	script := `$ErrorActionPreference='Stop'
$root=$env:SWITCHDESK_INSTALL_ROOT
$exe=Join-Path $root 'SwitchDesk.exe'
$desktop=[Environment]::GetFolderPath('Desktop')
$start=Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\SwitchDesk'
[IO.Directory]::CreateDirectory($start) | Out-Null
$shell=New-Object -ComObject WScript.Shell
foreach($path in @((Join-Path $desktop '鸳鸯共屏.lnk'),(Join-Path $start '鸳鸯共屏.lnk'))) {
 $shortcut=$shell.CreateShortcut($path);$shortcut.TargetPath=$exe;$shortcut.WorkingDirectory=$root;$shortcut.Description='鸳鸯共屏 · 两台电脑，一屏切换。';$shortcut.Save()
}
$shortcut=$shell.CreateShortcut((Join-Path $start 'Diagnostics.lnk'));$shortcut.TargetPath=$exe;$shortcut.Arguments='--diagnostics';$shortcut.WorkingDirectory=$root;$shortcut.Save()
$shortcut=$shell.CreateShortcut((Join-Path $start 'Uninstall.lnk'));$shortcut.TargetPath=$exe;$shortcut.Arguments='--uninstall';$shortcut.Save()
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SwitchDesk'
New-Item $key -Force | Out-Null
$values=@{DisplayName='鸳鸯共屏';DisplayVersion=$env:SWITCHDESK_VERSION;Publisher='SwitchDesk Development';InstallLocation=$root;DisplayIcon=$exe;UninstallString=('"'+$exe+'" --uninstall')}
foreach($name in $values.Keys){New-ItemProperty $key -Name $name -Value $values[$name] -PropertyType String -Force | Out-Null}
New-ItemProperty $key -Name NoModify -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty $key -Name NoRepair -Value 1 -PropertyType DWord -Force | Out-Null
`
	return powershell(script, []string{"SWITCHDESK_INSTALL_ROOT=" + root, "SWITCHDESK_VERSION=" + version})
}
func installPackage(update func(int, string)) error {
	if len(payload) == 0 {
		return fmt.Errorf("未嵌入安装内容")
	}
	update(0, "正在停止旧版本…")
	if err := stopRunning(); err != nil {
		return err
	}
	target := installPath()
	parent := filepath.Dir(target)
	if err := os.MkdirAll(parent, 0755); err != nil {
		return err
	}
	stage, err := os.MkdirTemp(parent, ".SwitchDesk-install-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	if err = extractVerified(payload, stage, func(p int, name string) { update(p*85/100, "正在安装 "+name) }); err != nil {
		return err
	}
	// Validate required files before replacing a previous installation.
	for _, name := range []string{"SwitchDesk.exe", "runtime/python.exe", "runtime/python313.dll", "runtime/python313._pth", "app/switchdesk/__main__.py", "app/switchdesk/static/index.html"} {
		path, e := safeArchivePath(stage, name)
		if e != nil {
			return e
		}
		if _, e = os.Stat(path); e != nil {
			return fmt.Errorf("安装内容缺失 %s", name)
		}
	}
	update(88, "正在部署应用…")
	backup := target + ".previous-" + fmt.Sprint(time.Now().UnixNano())
	hadPrevious := false
	if _, err = os.Stat(target); err == nil {
		if _, err = os.Stat(filepath.Join(target, "SwitchDesk.exe")); err != nil {
			return fmt.Errorf("安装目录不是已有的鸳鸯共屏目录，请先检查：%s", target)
		}
		if err = os.Rename(target, backup); err != nil {
			return fmt.Errorf("旧版本仍在使用，请退出托盘程序后重试：%w", err)
		}
		hadPrevious = true
	}
	if err = os.Rename(stage, target); err != nil {
		if hadPrevious {
			os.Rename(backup, target)
		}
		return err
	}
	update(93, "正在创建快捷方式与卸载入口…")
	if err = addShortcutsAndRegistry(target); err != nil {
		// Preserve the working installation and give a visible manual launch path.
		return fmt.Errorf("程序已安装到 %s，但快捷方式创建失败。可直接运行其中的 SwitchDesk.exe。详情：%w", target, err)
	}
	if hadPrevious {
		os.RemoveAll(backup)
	}
	update(100, "安装完成。运行环境已内置，可离线启动。")
	return nil
}
func runInstaller() error {
	syscallInitCommonControls()
	instance, err := registerClass("SwitchDesk.Setup.v2", func(window uintptr, msg uint32, w, l uintptr) uintptr {
		switch msg {
		case 0x111:
			if w&0xFFFF == 101 {
				if installCompleted {
					cmd := exec.Command(filepath.Join(installPath(), "SwitchDesk.exe"))
					hide(cmd)
					if e := cmd.Start(); e != nil {
						fail(e)
						return 0
					}
					go cmd.Wait()
					postMessage.Call(window, 0x10, 0, 0)
					return 0
				}
				if installBusy {
					return 0
				}
				installBusy = true
				user32.NewProc("EnableWindow").Call(installButton, 0)
				go func() {
					result := installPackage(func(p int, label string) {
						setWindowText.Call(statusLabel, uintptr(unsafe.Pointer(wide(label))))
						sendMessage.Call(progressBar, 0x402, uintptr(p), 0)
					})
					installDone <- result
					postMessage.Call(window, 0x8002, 0, 0)
				}()
			}
			return 0
		case 0x8002:
			installResult := <-installDone
			installBusy = false
			user32.NewProc("EnableWindow").Call(installButton, 1)
			if installResult != nil {
				setWindowText.Call(statusLabel, uintptr(unsafe.Pointer(wide("安装未完整完成，请查看错误信息。"))))
				fail(installResult)
				setWindowText.Call(installButton, uintptr(unsafe.Pointer(wide("重试安装"))))
			} else {
				installCompleted = true
				setWindowText.Call(installButton, uintptr(unsafe.Pointer(wide("启动鸳鸯共屏"))))
			}
			return 0
		case 0x10:
			if installBusy {
				return 0
			}
			user32.NewProc("DestroyWindow").Call(window)
			return 0
		case 0x2:
			user32.NewProc("PostQuitMessage").Call(0)
			return 0
		}
		r, _, _ := defWindowProc.Call(window, uintptr(msg), w, l)
		return r
	})
	if err != nil {
		return err
	}
	window, _, err := createWindow.Call(0, uintptr(unsafe.Pointer(wide("SwitchDesk.Setup.v2"))), uintptr(unsafe.Pointer(wide("鸳鸯共屏 SwitchDesk · Windows 安装"))), 0x00C80000|0x00080000|0x00020000, 0x80000000, 0x80000000, 650, 415, 0, 0, instance, 0)
	if window == 0 {
		return err
	}
	progressWindow = window
	createControl("STATIC", "鸳鸯共屏 SwitchDesk  "+version, window, 0, 28, 24, 580, 28, 0)
	createControl("STATIC", "一键切屏 · 网络键鼠 · 局域网文件传输", window, 0, 28, 63, 580, 24, 0)
	createControl("STATIC", "Windows 10 / 11 · 64 位 · 离线安装 · 无需管理员权限", window, 0, 28, 103, 580, 24, 0)
	createControl("STATIC", "安装目录："+installPath(), window, 0, 28, 143, 580, 48, 0)
	statusLabel = createControl("STATIC", "点击安装，将创建桌面与开始菜单快捷方式。", window, 0, 28, 208, 580, 43, 0)
	progressBar = createControl("msctls_progress32", "", window, 0, 28, 260, 580, 18, 0)
	sendMessage.Call(progressBar, 0x401, 0, 100<<16)
	installButton = createControl("BUTTON", "安装鸳鸯共屏", window, 101, 438, 305, 170, 36, 1)
	user32.NewProc("ShowWindow").Call(window, 5)
	user32.NewProc("UpdateWindow").Call(window)
	loopMessages()
	return nil
}
func syscallInitCommonControls() {
	type controls struct{ Size, Classes uint32 }
	value := controls{Size: 8, Classes: 0x20}
	proc := syscallDLL("comctl32.dll", "InitCommonControlsEx")
	proc.Call(uintptr(unsafe.Pointer(&value)))
}
func startUninstall() error {
	current, err := os.Executable()
	if err != nil {
		return err
	}
	temp, err := os.CreateTemp("", "SwitchDesk-Uninstall-*.exe")
	if err != nil {
		return err
	}
	name := temp.Name()
	temp.Close()
	data, err := os.ReadFile(current)
	if err != nil {
		return err
	}
	if err = os.WriteFile(name, data, 0700); err != nil {
		return err
	}
	cmd := exec.Command(name, "--remove")
	hide(cmd)
	return cmd.Start()
}
func removeInstallation() error {
	if !question("卸载鸳鸯共屏", "要卸载鸳鸯共屏 SwitchDesk 吗？\n\n会删除程序和快捷方式。你的配对配置、接收文件和日志会保留。") {
		return nil
	}
	if err := stopRunning(); err != nil {
		return err
	}
	root := installPath()
	if _, err := os.Stat(filepath.Join(root, "SwitchDesk.exe")); err != nil {
		return fmt.Errorf("未找到鸳鸯共屏安装目录：%s", root)
	}
	// Only remove the application-owned, fixed per-user installation location.
	if err := os.RemoveAll(root); err != nil {
		return err
	}
	script := `$ErrorActionPreference='Stop'
$desktop=Join-Path ([Environment]::GetFolderPath('Desktop')) '鸳鸯共屏.lnk'
if(Test-Path -LiteralPath $desktop){Remove-Item -LiteralPath $desktop -Force}
$start=Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\SwitchDesk'
if(Test-Path -LiteralPath $start){Remove-Item -LiteralPath $start -Recurse -Force}
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SwitchDesk'
if(Test-Path $key){Remove-Item $key -Recurse -Force}
`
	if err := powershell(script, nil); err != nil {
		return err
	}
	info("鸳鸯共屏 SwitchDesk", "卸载完成。配置与接收文件已保留在：\n"+dataPath())
	return nil
}

// A wrapper keeps common-control imports in the Windows-only source set.
func syscallDLL(dll, name string) *syscall.LazyProc {
	return syscall.NewLazyDLL(strings.TrimSpace(dll)).NewProc(name)
}
