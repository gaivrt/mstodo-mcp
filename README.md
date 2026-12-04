# mstodo-mcp

给 AI agent 用的 Microsoft To Do MCP server。默认本地 stdio 运行，也可以用 HTTP 模式放到自己的服务器上；直接调用 Microsoft Graph，面向个人 Microsoft 账号。

> 本项目由 Claude Fable 5.2（max effort）通过 Claude Code 开发。

## 它解决了什么

常见的 To Do MCP server 把 Graph API 原样搬成工具，agent 用起来很费劲。这个项目是按 agent 的实际用法设计的：

- **不需要 client secret。** 用 public client + PKCE 在本机浏览器登录，token 交给操作系统加密保存（Windows 上是 DPAPI），不落明文。
- **跨列表查询。** `find_tasks` 一次查所有列表：今天到期、已过期、未来几天、重要、已完成，还可以按关键词和分类筛选，不必先知道任务在哪个列表。
- **短任务编号。** 每个任务有一个短 handle，后续操作都用它，不用搬运一百多个字符的 Graph ID。
- **批量操作。** 一次调用可以创建、修改、完成、删除或移动多条任务，逐条报告结果，哪条失败、为什么失败都说清楚。
- **日期按你的时区算。** 到期日和提醒都用本地时区解释和显示，不会差一天；完成日期也会尽量还原成本地日期（例外见“已知限制”）。
- **重复任务写得对。** 创建时的请求写法在真实账号上逐种规则验证过，修改由两个实测过的请求拼成（Graph 对重复任务有几处文档没写的行为，见“已知限制”）。
- **只读模式。** 设 `MSTODO_READ_ONLY=1` 后只注册读取类工具和账号工具，登录时也只申请读权限。
- **失败时说实话。** 每条结果分三种：做成了、没做（任务原样，可以重试）、需要检查（请求可能已经送达，或任务只改了一部分）。批量调用的第一行会分别数出这三种各有几条。

## 准备

- Windows 原生环境（PowerShell）。目前只在这上面实测过；WSL / Linux 下没有跑过，登录信息也和 Windows 不通用，要在那边另外登录一次（没有浏览器时用 `login --device`；没有可用的加密存储时见“设置”里的 `MSTODO_ALLOW_PLAINTEXT_CACHE`）。
- [uv](https://docs.astral.sh/uv/)。Python 3.12 由 uv 自动安装。
- 一个 client ID（下面一节教你拿，只需要做一次）。

## 第一步：注册应用，拿到 client ID

微软要求每个读写你数据的程序先登记一个“应用身份”，登记后得到的那串 GUID 就是 client ID。它不是密码，别人拿到它也读不到你的任务，登录仍然要你本人在浏览器里确认。登记免费。

应用必须登记在一个“目录”（tenant）里。纯个人账号默认没有目录，登录 `entra.microsoft.com` 时如果看到“所选的用户帐户在租户 Microsoft Services 中不存在”，说的就是这件事。开一个 Azure 账户（学生版不用信用卡）就会自动得到一个目录，之后改用 `portal.azure.com`。

有了目录之后：

1. 打开 <https://portal.azure.com>，顶部搜索 `App registrations`，点 **New registration**。
2. Name 随便填，比如 `mstodo-mcp`（登录同意页会显示这个名字）。
3. Supported account types 选 **Any Entra ID Tenant + Personal Microsoft accounts**。
4. 点 **Register**，在 Overview 页复制 **Application (client) ID**。
5. 左侧 **Authentication** → **Add a platform** → **Mobile and desktop applications**，Redirect URI 填 `http://localhost`。
6. 同一页 **Advanced settings** 里把 **Allow public client flows** 设为 Yes，点 **Save**。

不要创建 client secret，API permissions 也不用加东西。

## 第二步：安装并登录

在项目目录下安装依赖：

```powershell
uv sync
```

登录（把 `<client-id>` 换成上一步复制的那串）。浏览器会弹出微软登录页，同意后完成；client ID 会被记住，以后不用再传：

```powershell
uv run mstodo-mcp login --client-id <client-id>
```

查看当前状态（登录的账号、时区、是否只读）：

```powershell
uv run mstodo-mcp status
```

其他命令：`uv run mstodo-mcp logout` 退出登录并清除缓存的账号；`login --device` 用设备码登录，适合本机打不开浏览器的情况。

## 第三步：接到 MCP 客户端

在客户端的 MCP 配置里加一项（路径换成你放项目的位置）：

```json
{
  "mcpServers": {
    "mstodo": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/microsoft-todo-mcp", "run", "mstodo-mcp"]
    }
  }
}
```

server 由客户端按需启动，不需要自己常驻运行。

如果第一次登录（带 `--client-id` 的那次）是在客户端已经启动 server 之后才做的，要在客户端里重连一次这个 server：client ID 只在 server 启动时读取。之后的登录、退出、换账号都不用重启。

## 远程使用（HTTP 模式）

claude.ai 网页版和手机端连不到你电脑上的本地程序，只能连公网上的 MCP server。要在这些地方用，把 server 跑在一台自己的服务器上：

```bash
mstodo-mcp serve --http 8765
```

它只监听 `http://127.0.0.1:8765/mcp`，**自己不做任何访问控制**：能访问这个地址的人就能读写、永久删除你的全部任务。所以不要直接把端口开到公网，前面放一个带 HTTPS 的反向代理，并且只转发一个别人猜不到的路径。nginx 的例子（`<随机串>` 用 `openssl rand -hex 24` 生成）：

```nginx
location ^~ /mstodo-<随机串>/ {
    proxy_pass http://127.0.0.1:8765/;
    proxy_set_header Host 127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_buffering off;
    access_log off;
}
```

`Host` 那一行不能省：server 只接受发给本机地址的请求。`access_log off` 是为了不把这个路径写进日志。

服务器上的准备：

- 没有浏览器，用 `mstodo-mcp login --client-id <client-id> --device` 登录，按提示在别的设备上输入代码。
- Linux 服务器一般没有系统加密存储，要设 `MSTODO_ALLOW_PLAINTEXT_CACHE=1`，token 会存成只有当前用户可读的文件。
- 服务器的系统时区多半不是你的，设 `MSTODO_TIMEZONE`。
- 运行 server 和执行 `login` 时的 `MSTODO_DATA_DIR` 要相同。

然后在 claude.ai 的 Settings → Connectors 里添加自定义 connector，地址填 `https://<你的域名>/mstodo-<随机串>/mcp`。这个地址本身就是密码，泄露了就换一个随机串。

服务器和本机各有一张任务编号表，同一条任务在两边的 handle 不同。

## 工具

一共 13 个。任务用 `find_tasks` 给出的短 handle 指代，列表用显示名指代（不分大小写，名字两边的 emoji 和标点可以省略）；两个列表重名时，`list_lists` 会给出各自的 id，用 id 指代。

| 工具 | 做什么 |
|---|---|
| `list_lists` | 列出所有列表，标出默认列表、“已标记的电子邮件”列表、共享的和别人拥有的 |
| `find_tasks` | 跨所有列表（或只在一个列表里）找任务。`view` 选范围：`open` 未完成、`today` 今天到期或已过期、`overdue` 已过期、`upcoming` 未来 `days` 天内到期、`important` 重要、`completed` 最近 `days` 天内完成；还可以加关键词 `query` 和分类 `category`。结果太多时分页 |
| `get_tasks` | 一次最多 50 条任务的全部内容：完整备注、编号的步骤、链接、附件清单、各个时间 |
| `create_tasks` | 一次最多 50 条。每条可以带列表、备注、到期日、提醒、重要性、分类、步骤、链接、重复规则 |
| `update_tasks` | 一次最多 50 条。只改给出的字段：标题、备注（整体替换或追加一行）、到期日、提醒、重要性、分类、状态、重复规则 |
| `complete_tasks` | 一次最多 50 条，标为完成；`reopen=true` 改回未开始。重复任务完成后会留在未完成里，到期日跳到下一次 |
| `move_tasks` | 一次最多 50 条，移到另一个列表：先复制，核对无误后再删原件。移动成功后 handle 仍然指这条任务（细节见“已知限制”） |
| `delete_tasks` | 一次最多 50 条，永久删除 |
| `edit_steps` | 改一个任务的步骤（子任务）：添加、勾选、取消勾选、改名、删除，一次调用可以混着做 |
| `create_list` | 新建一个空列表 |
| `rename_list` | 给列表改名，里面的任务和它们的 handle 不变 |
| `delete_list` | 删除列表。空的、没共享的直接删；里面还有任务或者是共享列表时要 `force=true`。默认列表、“已标记的电子邮件”列表和别人拥有的列表不会被删 |
| `account` | `status` 看保存的是哪个账号的登录（不联网验证它是否还有效）、时区、是否只读、版本；`login` 在本机弹出浏览器登录；`logout` 退出 |

批量工具逐条报告：一条失败不影响其他条，也不会回滚已经成功的。`create_tasks` 和 `move_tasks` 按给出的顺序一条一条做，遇到网络中断或登录失效就停下，后面的条目标为“未尝试”（这些任务原样没动），不会在情况不明时继续发请求。

日期的写法：到期日是 `YYYY-MM-DD`、`today`、`tomorrow` 或 `+3d`；提醒再加一个时间，如 `2026-12-09 18:30`、`tomorrow 09:00`。重复规则是 `daily`、`weekdays`、`weekly`、`monthly`、`yearly`、`every 2 weeks` 这类写法，按周的可以指定星期几，如 `weekly on mon, thu`。在 `update_tasks` 里写 `none` 表示去掉到期日、提醒或重复规则。

只读模式下只有 `list_lists`、`find_tasks`、`get_tasks` 和 `account` 四个。

## 设置

全部通过环境变量给，写在 MCP 配置的 `env` 里即可，都是可选的。开关类变量认 `1`/`true`/`yes`/`on` 和 `0`/`false`/`no`/`off`，写成别的值会直接报错，不会被悄悄当成关闭。

| 环境变量 | 作用 | 不设时 |
|---|---|---|
| `MSTODO_TIMEZONE` | 你的时区，IANA 名称，如 `Asia/Shanghai`。“今天”、到期日、提醒时间都按它解释 | 用系统时区 |
| `MSTODO_READ_ONLY` | 只读模式：只注册读取类工具和 `account`，token 只申请 `Tasks.Read` 权限 | 关闭 |
| `MSTODO_CLIENT_ID` | client ID，优先于 `login --client-id` 记住的那个 | 用记住的那个 |
| `MSTODO_DATA_DIR` | 数据目录：记住的 client ID、加密的 token 缓存、任务编号表都在里面 | Windows 上是 `%LOCALAPPDATA%\mstodo-mcp` |
| `MSTODO_AUTHORITY` | 登录端点，一般不用改 | `https://login.microsoftonline.com/common` |
| `MSTODO_ALLOW_PLAINTEXT_CACHE` | 系统没有可用的加密存储时（比如没装 libsecret 的 Linux），允许把 token 不加密地存成文件 | 关闭，这种情况下登录会报错并说明原因 |

只读模式的例子：

```json
{
  "mcpServers": {
    "mstodo": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/microsoft-todo-mcp", "run", "mstodo-mcp"],
      "env": { "MSTODO_READ_ONLY": "1" }
    }
  }
}
```

## 已知限制

- **完成日期有时差一天。** 通过 API 完成任务时，Graph 只记下 UTC 日期，事后也改不了。server 会用任务的“最后修改时间”把它换算回你所在时区的日期，所以完成后没再动过的任务是准的。完成后又被改过的任务没法还原：在东八区，0 点到 8 点之间完成的任务会显示成前一天；完成和修改正好跨过本地零点时，会显示成后一天。重复任务完成后留下的那条已完成记录不受影响。
- **重复任务。**
  - 支持的规则是每 N 天、周、月、年，按周的可以指定星期几。新建的规则都不带结束条件。
  - 到期日必须是规则里的某一天：给 `weekly on mon, thu` 配一个周五的到期日，到期日会落到下一个周一，结果里会说明。
  - 直接改重复任务的到期日或规则，Graph 会回答成功，实际存下的却可能是另一个日期。所以这类修改分两步发：先清掉，再重写。第二步如果失败，结果里会写明任务现在缺什么、用哪两个值可以补回来。
  - 涉及重复规则的修改（改规则，或者改重复任务的到期日）不能和改状态放在同一条里，也不能用在已完成的任务上。
  - 其他客户端建的“每月第一个周五”这类规则，以及带结束日期或重复次数的规则，可以正常读、完成、删除，也可以改标题、备注等；只改到期日会被拒绝，要连同新的 `repeat` 一起给。这类任务在未完成时也不能用 `move_tasks` 移动（副本上的规则写不回原样），要在 To Do 应用里移。
- **移动是“复制后删除”。** Graph 没有移动任务的接口。`move_tasks` 在目标列表里建一份副本，读回来和原件逐项核对，一致才删原件；不一致就把副本删掉，原件不动。
  - 带不过去的：创建时间、各步骤的勾选时间、已完成任务上残留的重复规则、已关闭的提醒留下的时间、其他应用挂在任务上的数据，以及 Graph 不提供的东西（是否在“我的一天”里、在列表里的位置、共享列表里指派给了谁）。步骤按 Graph 给出的顺序重建，在应用里手动拖过的顺序不一定保留。
  - 不能移动的：带附件的任务；“已标记的电子邮件”列表里的任务（也不能移进这个列表）；上面说的那类重复规则的未完成任务；副本核对不一致的任务，比如其他应用写的带格式（HTML）备注。这些要在 To Do 应用里移。
  - 每条任务大约要十个请求，逐条顺序执行，一次移很多条会比较慢。客户端如果等到超时，用 `find_tasks` 看实际结果：任何情况下都是先有完整的副本才删原件，原件不会丢，最多在目标列表里多出一份副本。
  - 复制和删除之间有一小段时间，这期间别的应用对原件的改动会丢。
  - 中途出错时（比如副本建好了但原件没删掉），结果里会写明两个列表里现在各有什么、下一步该做什么。
- **附件只能看。** `get_tasks` 会列出附件的文件名、类型和大小，不能上传，也不能下载。
- **已完成视图有时间窗口。** `find_tasks(view="completed")` 默认只看最近 7 天完成的任务，用 `days` 放宽，最大 3650。
- **删除不可撤销。** `delete_tasks` 和 `delete_list` 是永久删除，server 没有回收站。
- **handle 是本机的。** 编号表存在数据目录里，换一台机器或换一个数据目录，同一条任务的 handle 会不同。
- **HTTP 模式没有自带的登录。** `serve --http` 只监听本机，放到公网要靠反向代理挡住外人，见“远程使用”。
- **只在个人 Microsoft 账号上实测过。** 工作或学校账号没有验证。

## 开发

```powershell
uv run pytest
```

```powershell
uv run ruff check
```

```powershell
uv run ruff format --check
```

测试全部跑在 `tests/fake_graph.py` 这个假的 Graph 上，不碰网络，也不碰真实账号。假 Graph 的行为是照着真实服务的实测结果写的。

实测用的是 `scripts/live_probe.py`。它**会访问你登录的真实账号**：读一遍列表清单，新建一个名为 `mstodo-mcp probe <日期时间>` 的临时列表，只在这个列表里创建和修改测试任务，结束时把列表删掉。它不读取、不修改你已有的任务；脚本对写操作有硬性检查，写到临时列表之外的请求会被拒绝。报告里不含列表名、任务标题和账号名。

| 命令 | 做什么 |
|---|---|
| `uv run python scripts/live_probe.py` | 跑全部实验，打印报告 |
| `uv run python scripts/live_probe.py --follow-up` | 只跑重复任务那一组实验 |
| `uv run python scripts/live_probe.py --cleanup` | 删除异常中断的运行留下的临时列表 |
| `uv run python scripts/live_probe.py --inspect "标题"` | 只读：把这个标题的任务按原始 JSON 打印出来 |

