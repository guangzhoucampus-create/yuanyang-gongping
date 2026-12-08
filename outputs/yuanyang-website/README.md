# 鸳鸯共屏官网

正式地址：https://gp.stb.ink/

2026-10-21 已部署至用户阿里云，采用独立网站目录、Nginx 站点配置、证书目录、日志轮换和证书续期任务。未修改其他域名解析及已有站点配置。完整位置与回退范围见 deploy/部署状态.md。

静态源码位于 dist/，含 0.5.2 Windows x64 安装包、Apple Silicon Mac 预览包、详细文字指南、公司版权与邮箱、用户协议和隐私协议。Mac 包需 Python 3.11+ 与 cryptography，网站已明确说明。

验证：正式 HTTPS 证书验证、HTTP 自动跳转通过，13 个公开文件全部经公网下载并核对 SHA256，证据见 deploy/public-https-verification.json；发布文件清单见 deploy/manifest-published.json。

2026-11-13：Apple风格官网与0.5.3两端下载已上线；13个文件公网HTTPS校验一致。最新证据见deploy/public-https-0.5.3-verification.json。

2026-11-13：官网下载升级0.5.4；自有授权改为专有，第三方许可及历史MIT权利保留。公网14个文件校验通过。
