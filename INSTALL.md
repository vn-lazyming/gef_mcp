# gdb-mcp — Hướng dẫn cài đặt trên máy mới

Cho phép một AI agent (Claude Code) điều khiển một phiên GDB đang chạy **gef hoặc
pwndbg** (tự nhận diện), trong khi bạn vẫn gõ tay bình thường ở cùng phiên gdb đó.
Mạnh cho **Linux kernel exploit / CTF pwn** khi dùng gef (bata24).

## Kiến trúc

```
Claude Code ──HTTP :9779──> broker.py (thường trú, chạy 1 lần/khởi động máy)
                                ▲ :9780
              gdb + gef/pwndbg ─┘   (mỗi phiên gdb: `source mcp.py` để gắn vào)
```

- `broker.py`: tiến trình thường trú. Giữ endpoint MCP ổn định → Claude kết nối **một
  lần**, không phải reconnect dù gdb tắt/mở liên tục.
- `mcp.py`: source trong gdb; tự dò gef/pwndbg rồi gắn phiên đó vào broker.

---

## 0. Yêu cầu

| Thành phần | Ghi chú |
|---|---|
| **GDB ≥ 9.2** có Python | `gdb --version`. |
| **Python 3.6+** | Cho broker. Chỉ thư viện chuẩn — **không cần pip install gì**. |
| **gef HOẶC pwndbg** | Đã load trong gdb. Tool tự nhận diện. (gef: https://github.com/bata24/gef · pwndbg: https://github.com/pwndbg/pwndbg) |
| **Claude Code CLI** | `claude --version` |
| 2 file của tool | `broker.py`, `mcp.py` |

> broker chạy bằng **python3 hệ thống**; `mcp.py` chạy bằng **python nhúng trong gdb**.
> Hai cái độc lập, nói chuyện qua TCP localhost — không cần trùng phiên bản.

---

## 1. Lấy mã nguồn

**Tool gdb-mcp chỉ gồm 2 file: `broker.py` + `mcp.py`.** gef/pwndbg là *prerequisite*
riêng — bạn đã có sẵn cái nào thì dùng cái đó, tool tự nhận.

```bash
mkdir -p ~/tools/gdb-mcp && cd ~/tools/gdb-mcp
# chép broker.py và mcp.py vào đây
export GDBMCP=~/tools/gdb-mcp
```

---

## 2. Đăng ký với Claude Code (LÀM 1 LẦN DUY NHẤT)

Dùng **user scope** (`-s user`) để hiện ở `/mcp` tại **mọi thư mục**:

```bash
claude mcp add -s user --transport http gdb http://127.0.0.1:9779/mcp
```

Kiểm tra: `claude mcp get gdb` → `Scope: User config (available in all your projects)`.

> ❗ Lỡ đăng ký local scope thì chỉ hiện ở 1 thư mục. Sửa:
> `claude mcp remove gdb -s local` rồi chạy lại lệnh add `-s user` ở trên.

---

## 3. Dùng mỗi ngày

### 3a. Chạy broker (1 lần sau khi bật máy, để yên)
```bash
python3 $GDBMCP/broker.py
```
Thấy `listening for Claude on http://127.0.0.1:9779/mcp ... waiting for gdb`.

### 3b. Mở Claude Code → `/mcp` thấy `gdb ✓ Connected`
Thứ tự đúng: **broker chạy TRƯỚC khi mở Claude**. Nếu Claude mở sẵn rồi mới chạy
broker → vào `/mcp` chọn `gdb` → **Reconnect**.

### 3c. Trong mỗi phiên gdb, gắn vào broker
Đã có gef/pwndbg chạy sẵn thì chỉ cần **một dòng** ở prompt:
```gdb
(gdb) source /đường/dẫn/mcp.py
```
Broker in `gdb attached` + `gdb plugin: gef`/`pwndbg`. Xong — AI điều khiển được, bạn
vẫn gõ tay bình thường.

> Mở gdb từ đầu: `gdb -q <target> -ex "source /đường/dẫn/mcp.py"` (gdb đã tự load
> gef/pwndbg qua `.gdbinit` của bạn).

---

## 4. Tiện ích tuỳ chọn

**Tự động source mcp.py mỗi lần mở gdb** — thêm vào `~/.gdbinit` (sau khi đã load gef/pwndbg):
```
source /home/USER/tools/gdb-mcp/mcp.py
```

**Tự động chạy broker khi đăng nhập** — chọn 1:
- Thêm vào `~/.bashrc`/`~/.zshrc`:
  ```bash
  pgrep -f "broker.py" >/dev/null || (python3 $GDBMCP/broker.py >/tmp/gdb-mcp-broker.log 2>&1 &)
  ```
- Hoặc systemd user service (`~/.config/systemd/user/gdb-mcp.service`):
  ```ini
  [Unit]
  Description=gdb-mcp broker
  [Service]
  ExecStart=/usr/bin/python3 %h/tools/gdb-mcp/broker.py
  Restart=always
  [Install]
  WantedBy=default.target
  ```
  ```bash
  systemctl --user enable --now gdb-mcp
  ```

---

## 5. Biến môi trường (đặt TRƯỚC khi chạy broker và gdb — phải khớp nhau)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `GDB_MCP_HOST` | `127.0.0.1` | Địa chỉ bind. **Giữ localhost** (đây là quyền điều khiển debugger). |
| `GDB_MCP_PORT` | `9779` | Cổng HTTP Claude kết nối. |
| `GDB_MCP_BACKEND_PORT` | `PORT+1` (9780) | Cổng kênh gdb↔broker. |
| `GDB_MCP_TIMEOUT` | `300` | Timeout mỗi lệnh (giây). |
| `GDB_MCP_MAX_OUTPUT` | `100000` | Cắt output 1 lệnh (ký tự) để khỏi ngốn context của AI. |
| `GDB_MCP_KEEP_COLOR` | `0` | `1` = giữ màu ANSI. |
| `GDB_MCP_PLUGIN` | *(auto)* | Ép `gef`/`pwndbg`/`gdb` thay vì tự dò. |

Đổi cổng thì đặt cùng giá trị cho cả broker, gdb, và URL khi `claude mcp add`.

---

## 6. Kiểm tra nhanh không cần Claude

```bash
# broker đang chạy + gdb đã source mcp.py, rồi:
curl -s -H Content-Type:application/json -X POST http://127.0.0.1:9779/mcp \
 -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"execute","arguments":{"command":"context regs"}}}' \
 | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["content"][0]["text"])'
```
Ra bảng thanh ghi = toàn tuyến hoạt động.

---

## 7. Khắc phục sự cố

| Triệu chứng | Cách xử lý |
|---|---|
| `/mcp` không thấy `gdb` | Đăng ký nhầm local scope → đổi sang `-s user` (mục 2). Rồi **thoát+mở lại Claude**. |
| `gdb` hiện nhưng **failed** | Broker chưa chạy → `python3 broker.py`, rồi `/mcp` → Reconnect. |
| Tool báo "No gdb session is attached" | Broker chạy nhưng chưa có gdb → vào gdb `source mcp.py`. |
| `cannot bind ... 9779/9780` | Đã có broker khác / cổng bận → kill cái cũ hoặc đổi `GDB_MCP_PORT`. |
| `continue`/`run` làm AI treo tới timeout | Bản chất: lệnh chặn main thread gdb. Đặt `tbreak` trước khi continue; hoặc Ctrl-C trong gdb để giành lại quyền. |

---

## Tóm tắt 30 giây

```bash
# 1 lần/máy:
claude mcp add -s user --transport http gdb http://127.0.0.1:9779/mcp

# 1 lần/khởi động máy:
python3 broker.py &

# mỗi phiên gdb (gef hoặc pwndbg đã load):
(gdb) source /path/to/mcp.py
```
