# gef-mcp — Hướng dẫn cài đặt trên máy mới

Cho phép một AI agent (Claude Code) điều khiển một phiên GDB đang chạy **bata24/gef**
(chuyên Linux kernel exploit / CTF pwn), trong khi bạn vẫn gõ tay bình thường ở cùng
phiên gdb đó.

## Kiến trúc (nhớ để khỏi rối khi cài)

```
Claude Code ──HTTP :9779──> broker.py (thường trú, chạy 1 lần/khởi động máy)
                                ▲ :9780
                   gdb + gef ───┘   (mỗi phiên gdb: `source mcp.py` để gắn vào)
```

- `broker.py`: tiến trình thường trú. Giữ endpoint MCP ổn định cho Claude → Claude
  kết nối **một lần**, không phải reconnect dù gdb tắt/mở liên tục.
- `mcp.py`: source trong gdb; gắn phiên gdb đó vào broker.

---

## 0. Yêu cầu

| Thành phần | Ghi chú |
|---|---|
| **GDB ≥ 9.2** có Python | `gdb --version`. gef cần bản có python (mặc định trên Fedora/Ubuntu đều có). |
| **Python 3.6+** | Cho broker. Chỉ dùng thư viện chuẩn — **không cần pip install gì cả**. |
| **bata24/gef** | File `gef.py`. Cài theo repo: https://github.com/bata24/gef |
| **Claude Code CLI** | `claude --version` |
| 2 file của tool | `broker.py`, `mcp.py` |

> Lưu ý: broker chạy bằng **python3 hệ thống**; `mcp.py` chạy bằng **python nhúng trong
> gdb**. Hai cái độc lập, nói chuyện qua TCP localhost — không cần trùng phiên bản.

---

## 1. Lấy mã nguồn

**Tool gef-mcp chỉ gồm 2 file: `broker.py` + `mcp.py`.** gef là *prerequisite* riêng,
không phải một phần của tool — `mcp.py` chỉ cần gef đang được load trong gdb.

```bash
# Thư mục tuỳ ý, ví dụ:
mkdir -p ~/tools/gef-mcp && cd ~/tools/gef-mcp

# 1a. Chép broker.py và mcp.py vào đây (từ máy cũ / bản bạn đang có). BẮT BUỘC.

# 1b. gef — CHỈ clone nếu máy này CHƯA có bata24/gef.
#     Đã dùng gef sẵn rồi thì BỎ QUA, dùng luôn bản gef của bạn.
git clone --depth 1 https://github.com/bata24/gef.git
#     (đủ tính năng nặng của gef thì chạy thêm script cài của nó: cd gef && ./install-uv.sh)
```

Đặt biến cho gọn (thêm vào `~/.bashrc`/`~/.zshrc` nếu muốn):
```bash
export GEFMCP=~/tools/gef-mcp        # nơi chứa broker.py, mcp.py
export GEFPY=$GEFMCP/gef/gef.py      # đường dẫn gef.py
```

---

## 2. Đăng ký với Claude Code (LÀM 1 LẦN DUY NHẤT)

Dùng **user scope** (`-s user`) để `gef` hiện ở `/mcp` tại **mọi thư mục**:

```bash
claude mcp add -s user --transport http gef http://127.0.0.1:9779/mcp
```

Kiểm tra: `claude mcp get gef` → phải thấy `Scope: User config (available in all your projects)`.

> ❗ Nếu lỡ đăng ký local scope, nó chỉ hiện ở đúng 1 thư mục. Sửa:
> `claude mcp remove gef -s local` rồi chạy lại lệnh add `-s user` ở trên.

---

## 3. Dùng mỗi ngày

### 3a. Chạy broker (1 lần sau khi bật máy, để yên)
```bash
python3 $GEFMCP/broker.py
```
Thấy `listening for Claude on http://127.0.0.1:9779/mcp ... waiting for gdb`.

### 3b. Mở Claude Code → `/mcp` thấy `gef ✓ Connected`
Thứ tự đúng: **broker chạy TRƯỚC khi mở Claude**. Nếu Claude mở sẵn rồi mới chạy
broker → vào `/mcp` chọn `gef` → **Reconnect**.

### 3c. Trong mỗi phiên gdb, gắn vào broker
Đã có gef chạy sẵn rồi thì chỉ cần **một dòng** ở prompt:
```gdb
(gdb) source /đường/dẫn/mcp.py
```
Broker sẽ in `gdb attached`. Xong — AI điều khiển được, bạn vẫn gõ tay bình thường.

> Mở gdb từ đầu (chưa load gef): nạp cả hai một lượt —
> ```bash
> gdb -nx -q <target> -ex "source /đường/dẫn/gef.py" -ex "source /đường/dẫn/mcp.py"
> ```
> (`-nx` để bỏ qua `.gdbinit` đang load pwndbg; phải load gef, KHÔNG phải pwndbg.)

---

## 4. Tiện ích tuỳ chọn (không bắt buộc)

**Tự động source mcp.py mỗi lần mở gdb** — thêm vào `~/.gdbinit` (sau khi đã load gef):
```
source /home/USER/tools/gef-mcp/gef/gef.py
source /home/USER/tools/gef-mcp/mcp.py
```

**Tự động chạy broker khi đăng nhập** — chọn 1 trong:
- Thêm vào `~/.bashrc`/`~/.zshrc`:
  ```bash
  pgrep -f "broker.py" >/dev/null || (python3 $GEFMCP/broker.py >/tmp/gef-broker.log 2>&1 &)
  ```
- Hoặc systemd user service (`~/.config/systemd/user/gef-broker.service`):
  ```ini
  [Unit]
  Description=gef-mcp broker
  [Service]
  ExecStart=/usr/bin/python3 %h/tools/gef-mcp/broker.py
  Restart=always
  [Install]
  WantedBy=default.target
  ```
  ```bash
  systemctl --user enable --now gef-broker
  ```

---

## 5. Cấu hình qua biến môi trường (đặt TRƯỚC khi chạy broker và gdb — phải khớp nhau)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `GEF_MCP_HOST` | `127.0.0.1` | Địa chỉ bind. **Giữ localhost** (đây là quyền điều khiển debugger). |
| `GEF_MCP_PORT` | `9779` | Cổng HTTP Claude kết nối. |
| `GEF_MCP_BACKEND_PORT` | `PORT+1` (9780) | Cổng kênh gdb↔broker. |
| `GEF_MCP_TIMEOUT` | `300` | Timeout mỗi lệnh (giây). |
| `GEF_MCP_KEEP_COLOR` | `0` | `1` = giữ màu ANSI trong output (mặc định bỏ cho AI dễ đọc). |

Đổi cổng thì **đặt cùng giá trị cho cả broker, gdb, và URL khi `claude mcp add`**.

---

## 6. Kiểm tra nhanh không cần Claude

```bash
# broker đang chạy + gdb đã source mcp.py, rồi:
curl -s -H Content-Type:application/json -X POST http://127.0.0.1:9779/mcp \
 -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"execute","arguments":{"command":"context regs"}}}' \
 | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["content"][0]["text"])'
```
Ra bảng thanh ghi của gef = toàn tuyến hoạt động.

---

## 7. Khắc phục sự cố

| Triệu chứng | Nguyên nhân & cách xử lý |
|---|---|
| `/mcp` không thấy `gef` | Đăng ký nhầm local scope → đổi sang `-s user` (mục 2). Rồi **thoát+mở lại Claude** (config nạp lúc khởi động). |
| `gef` hiện nhưng **failed** | Broker chưa chạy → `python3 broker.py`, rồi `/mcp` → Reconnect. |
| Tool trả "No gdb session is attached" | Broker chạy nhưng chưa có gdb → vào gdb `source mcp.py`. |
| `cannot bind ... 9779` | Đã có broker khác / cổng bận → kill cái cũ hoặc đổi `GEF_MCP_PORT`. |
| Lệnh gef không có tác dụng / lỗi lạ | gdb đang load **pwndbg** chứ không phải gef. Dùng `-nx` rồi `source gef.py`. |
| `continue`/`run` làm AI treo tới timeout | Bản chất: lệnh chặn main thread gdb. Đặt `tbreak` trước khi continue; hoặc bấm Ctrl-C trong gdb để giành lại quyền. |

---

## Tóm tắt 30 giây

```bash
# 1 lần/máy:
#   (chỉ nếu CHƯA có gef) git clone --depth 1 https://github.com/bata24/gef.git
claude mcp add -s user --transport http gef http://127.0.0.1:9779/mcp

# 1 lần/khởi động máy:
python3 broker.py &

# mỗi phiên gdb (gef của bạn ở đâu thì trỏ vào đó):
gdb -nx -q <target> -ex "source /path/to/gef.py" -ex "source mcp.py"
# -> mở Claude Code, /mcp thấy gef ✓ Connected
```
