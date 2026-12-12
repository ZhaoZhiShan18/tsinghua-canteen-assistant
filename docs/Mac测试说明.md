# Mac 测试

项目采用 Python 后端和浏览器界面，可以在 macOS 上运行。Windows 包中的 `runtime/python.exe` 仅用于 Windows，Mac 启动器会改用本机 Python。

1. 保留完整项目目录，安装 Python 3.10 或更高版本（本机已有且依赖齐全时无需安装）。
2. 双击根目录的 `双击启动Mac.command`，浏览器会自动打开本地页面。首次缺少依赖时会创建 `.venv-mac` 并联网安装。
3. 保持终端窗口开启，结束测试时按 Ctrl+C。

若系统阻止打开，先在 Finder 中右键文件选择“打开”。也可以在项目目录的终端执行：

```bash
bash 双击启动Mac.command
```

基础选餐、手动记录和回顾可离线使用。拍照识图和百炼辅助理解需在项目根目录 `.env` 中配置有效的 `DASHSCOPE_API_KEY`，并能访问模型服务。不要把密钥放进代码或分享包。

Mac 和 Windows 使用相同的 `data/app.db` 数据库结构。测试会读写当前目录的数据，若需保留原始记录，请先备份 `data/app.db`。本启动器是源码运行方式，不是无需 Python 的独立 Mac 应用。
