# 鸳鸯共屏

两台电脑，一屏切换。支持 Windows ↔ Windows、Mac ↔ Mac、Mac ↔ Windows 的局域网配对、DDC/CI 切屏、键鼠共享、文件和文字互传。

本项目自 2026-12-14 起公开源代码，当前仓库自有代码采用 MIT 许可证，详见 [LICENSE](LICENSE)。允许按 MIT 条款使用、修改、再分发及商用，第三方组件仍适用各自许可证。开源代码许可不授予冒用品牌或声称官方背书的权利。此前分发的安装包以其随附许可为准；本次未重新打包或替换官网安装包。

## 项目目录

- `outputs/SwitchDesk/`：跨平台客户端、原生启动器、构建脚本、测试、第三方源码及许可证。
- `outputs/yuanyang-website/dist/`：已发布官网的静态源码及下载清单。
- `outputs/鸳鸯共屏-品牌设计/`：品牌与营销素材。
- `outputs/双机切换软件-需求与开发计划.md`：早期产品需求记录，当前行为以代码和版本说明为准。

## 开发与验证

客户端入口和构建方法见 `outputs/SwitchDesk/README.md`。首次从仓库构建 Mac 时，先运行 `outputs/SwitchDesk/build-mac.command` 生成 m1ddc，再运行 `build-app-mac.command`。Windows 构建需要 Go 与固定 SHA256 的官方 Python embeddable ZIP，参数见 `build-windows.py --help`；不在仓库保存这些工具链和缓存。

运行客户端测试：

```sh
cd outputs/SwitchDesk
python3 -m unittest discover -s tests
```

官网是静态文件，可直接使用本机 HTTP 服务预览。安装包不纳入 Git，正式下载位于 https://gp.stb.ink/ ，当前版本 0.5.4；官网 `downloads/releases.json` 记录文件名、大小及 SHA256。

## 发行边界

Mac 当前为 Apple Silicon 预览包，需外部 Python 3.11+ 和 cryptography，未经过 Apple 公证；Windows x64 包未签名。源码测试与包结构验证不代替 Windows/显示器实机验收。0.5.4 补齐许可证并调整自有授权，未启用收费或激活。

不提交配对凭据、设备证书、接收文件、本机配置、安装包、应用构建副本或缓存。公开提交或 Release 前，请检查其中不含上述本机数据与凭据。

广州万牛教育科技有限公司版权所有。联系邮箱：gzcampus@outlook.com。
