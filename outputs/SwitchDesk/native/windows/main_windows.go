//go:build windows

package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"time"
)

func main() {
	runtime.LockOSThread()
	if os.Getenv("LOCALAPPDATA") == "" {
		fail(fmt.Errorf("Windows LOCALAPPDATA 环境变量缺失"))
		return
	}
	if len(os.Args) > 1 {
		switch os.Args[1] {
		case "--uninstall":
			if err := startUninstall(); err != nil {
				fail(err)
			}
			return
		case "--remove":
			if err := removeInstallation(); err != nil {
				fail(err)
			}
			return
		case "--diagnostics":
			if live, err := readInstance(); err == nil {
				currentURL = live.URL
			}
			if err := runDiagnostics(); err != nil {
				fail(err)
			}
			return
		}
	}
	if len(payload) > 0 {
		if err := runInstaller(); err != nil {
			fail(err)
		}
		return
	}
	mutex, exists, err := singleInstance()
	if err != nil {
		fail(err)
		return
	}
	defer kernel32.NewProc("CloseHandle").Call(mutex)
	if exists {
		for i := 0; i < 25; i++ {
			if existing, e := readInstance(); e == nil {
				if _, e = localRequest(existing.URL, "/api/state"); e == nil {
					if e = openConsole(existing.URL); e != nil {
						fail(e)
					}
					return
				}
			}
			time.Sleep(200 * time.Millisecond)
		}
		fail(fmt.Errorf("鸳鸯共屏正在启动或退出，请稍等片刻。日志目录：%s", filepath.Join(dataPath(), "Logs")))
		return
	}
	if err = startBackend(); err != nil {
		quitBackend()
		fail(err)
		return
	}
	defer quitBackend()
	if err = runTray(); err != nil {
		fail(err)
	}
}
