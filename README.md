# 饭有谱 · 清华园饮食助手

在清华园，饭前按预算和口味找一餐，饭后按实际吃下的份量记一餐。饭有谱把食堂、外卖和家常菜放进同一本饮食日历，并用当天已记录的饮食帮助安排下一餐。

**课堂演示优化版** · [本轮修改汇总](docs/修改汇总-2026-12.md) · [产品说明](docs/产品说明.md) · [Mac 测试说明](docs/Mac测试说明.md)

基于小组原项目 [tsinghua-canteen-assistant v0.4.2-r1](https://github.com/CassieCui-2026/tsinghua-canteen-assistant/releases/tag/v0.4.2-r1) 继续完善。本仓库包含更新后的源码；原发布页的 Windows 可执行包不包含本轮修改。

## 三分钟上手

1. 下载 Windows 便携包，**完整解压**到可写目录，进入 `Canteen` 文件夹，双击 `双击启动.cmd`。浏览器会自动打开本机页面，电脑无需另装 Python 或 Node.js。
2. 用演示账号体验历史记录，或注册账号从空白日历开始。在「我的」填写常去食堂、每餐预算、忌口和过敏原。需要时勾选训练日。
3. 在「今天」选餐，或输入「想吃川菜，预算30元」。点「换一份」可沿用条件并优先换一道主菜。也可以接着说「再换一下，预算二十」。
4. 在「就吃这个」或「不吃食堂」记录实际吃的菜。支持拍照、文字、分份和包装标签。保存后在「记录」查看当天营养和两周回顾。

## 模型配置

复制 `.env.example` 为 `.env`，填入你自己的 Key 后重启。支持 OpenAI 兼容接口，文本与识图模型可以分别设置。例如（Key 保留在本机）：

```dotenv
MODEL_API_KEY=你的Key
MODEL_BASE_URL=https://llmapi.paratera.com/v1
TEXT_MODEL=GLM-4-Flash
VISION_MODEL=GLM-4.5V
```

若填写 `TEXT_BASE_URL` 或 `VISION_BASE_URL`，会覆盖通用地址；换平台时要一并修改。百炼也可使用 `DASHSCOPE_API_KEY` 与其兼容地址。识图模型必须支持图片输入。

| 操作 | 模型接收内容 |
| --- | --- |
| 勾选 AI 理解后提交点餐 | 当前点餐原句 |
| 点击拍照识别 | 选中的 JPG/PNG 图片（最多6 MB）与识图任务 |
| 使用补充食物营养估算 | 该项食物和份量描述 |
| 获取推荐理由 | 当前搭配、目标及价格和营养参考事实 |

菜品筛选、参考价、营养加总和导出在程序内完成。模型理解失败时保留本地规则，识图失败时可以手工记餐。照片识别和份量需要用户核对，模型与本地营养值均非食堂实测。

## 从源码运行

在仓库根目录执行以下 PowerShell 命令。开发环境建议用 Python 3.11、uv 和带 npm 的 Node.js 22。

```powershell
uv venv --python 3.11
uv pip install --python .venv/Scripts/python.exe -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

打开浏览器访问 `http://127.0.0.1:8000`。需要前端热更新时保留后端，再另开终端运行 `npm --prefix frontend run dev`。

测试从仓库根目录运行。在开发环境中，测试会用种子库副本检查点餐、换餐、记录、营养折算和周期统计。

```powershell
$env:PYTHONPATH = 'backend'
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

| 路径 | 内容 |
| --- | --- |
| `backend/app` | FastAPI、点餐解析、菜单筛选、营养估算、SQLite 操作和模型调用 |
| `frontend/src`、`frontend/public` | React 和 TypeScript 界面、水彩插画 |
| `data/menu-seed.db` | 源码包的干净菜单种子库，包含 15 家食堂和 1,019 条菜品记录 |
| `tests`、`docs` | 回归测试、产品说明、v2 对比和课堂演示步骤 |

## 数据与升级

退出时关闭启动窗口，或在窗口内按 Ctrl+C。SQLite 记录在 `data/app.db`，餐盘照片在 `data/uploads/`，模型配置在 `.env`。如需升级并保留记录，先退出旧版，再将新版解压到新目录，并把旧目录中这些项目复制到对应位置。建议保留旧目录作为备份。发布包中的数据库仅含菜谱基础数据和可供初始化的演示素材，个人记录、照片和密钥留在本机。

## Mac/Linux 与演示账号

先安装 Python 3.10+ 和 Node.js，然后在项目目录运行：

```bash
python3 -m venv .venv-mac
.venv-mac/bin/python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
PYTHONPATH=backend .venv-mac/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Mac 编译前端后也可以双击 `双击启动Mac.command`。数据目录首次运行时自动初始化。

如需课堂演示的两周虚构记录，另运行 `.venv-mac/bin/python scripts/create_showcase_account.py`。然后可点击“使用完整演示账号”：`清华体验官（演示）` / `demo2026`。脚本会拒绝覆盖同名账号。内置图片均为标注的 AI 示意图，非食堂实拍；原始本机数据库和个人照片未上传。

本项目用于本机测试和课程展示，默认演示账号并非面向公网的账号安全方案。

