# 登录模块说明

> 位置：`backend/app/auth/`
> 对应契约：`docs/api/接口契约.md` 第 6 节
> 职责：登录、令牌签发与校验、持久化登录（refresh Cookie）、登出、游客注册、游客忘记密码、管理员用户管理
> 游客注册与验证码的完整说明见 `docs/auth/游客注册开发文档.md`
> 忘记密码的完整说明见 `docs/auth/忘记密码开发文档.md`
> 管理员用户管理（列表 / 新增 / 修改 / 重置密码 / 删除）见 `docs/auth/用户管理开发文档.md`

---

## 1. 模块定位

本模块是公共底座的一部分，为前端和后续各业务接口提供统一的登录态能力。

采用 **access token + refresh token** 双令牌设计：

- **access token**：短期（15 分钟），前端只放内存，请求时放 `Authorization: Bearer <token>`
- **refresh token**：长期（7 天滑动），由后端写入 HttpOnly Cookie，前端读不到，用于换新的 access token
- **会话存数据库**：后端重启后登录态不丢

一句话：**真正的持久化凭证在 HttpOnly Cookie + 数据库里，前端代码不保存任何登录凭证。**

---

## 2. 目录结构

```
backend/app/
├── database.py           # 公共数据库层：连接、会话、建表（auth 与 agent 共用）
└── auth/
    ├── __init__.py       # 空文件，标识这是一个 Python 包
    ├── settings.py       # 本模块配置：token 有效期、Cookie 名称
    ├── models.py         # 数据模型：AccessToken、RefreshToken
    ├── service.py        # 能力层：账号密码校验
    ├── store.py          # 存储层：会话表的读写（基于 SQLAlchemy）
    ├── security.py       # 工具层：Cookie 读写、Bearer 解析、当前用户
    ├── router.py         # 传输层：HTTP 路由与统一响应包装
    └── tests/
        ├── __init__.py
        └── test_auth.py  # 鉴权相关 pytest 测试
```

分层关系：

```
router.py（HTTP 参数 / 响应）
   ├── service.py（账号校验）
   ├── store.py（会话持久化）
   └── security.py（Cookie / token 工具）
             │
             ▼
      app/database.py（统一数据库连接）
```

业务能力（`service.py`）不依赖 FastAPI，将来若封装成 MCP 工具，可以直接复用。

---

## 3. 数据存储

整个后端共用一个数据库：

- 本地默认：`backend/data/campus.db`（SQLite，已在 `.gitignore` 中排除）
- 表结构由 SQLAlchemy 模型定义，调用 `init_db()` 时创建

目前 `campus.db` 中的表：

| 表 | 所属模块 |
| --- | --- |
| `users` | 登录（校内账号：管理员 / 老师 / 学生） |
| `student_profiles` | 登录（学生档案，生成文档扉页用） |
| `teacher_profiles` | 登录（教师档案） |
| `visitors` | 登录（游客账号，校外人员自助注册） |
| `visitor_codes` | 登录（手机验证码：注册与忘记密码共用） |
| `user_avatars` | 登录（账号自定义头像） |
| `access_tokens` | 登录 |
| `refresh_tokens` | 登录 |
| `agent_chat_records` | 办公 Agent（聊天记录） |

### 3.1 `access_tokens` 表

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `token_hash` | TEXT PRIMARY KEY | access token 的 SHA-256，**不存明文** |
| `user_id` | TEXT | 用户 ID，如 `u-001` |
| `username` | TEXT | 用户名 |
| `role` | TEXT | 角色（`admin` / `teacher` / `student` / `visitor`） |
| `created_at` | REAL | 签发时间（Unix 时间戳） |
| `expires_at` | REAL | 过期时间（Unix 时间戳） |

### 3.2 `refresh_tokens` 表

字段同 `access_tokens`，但 `expires_at` 是 7 天后的时间，并在每次刷新时重新计算。

### 3.3 为什么存哈希

数据库里只有哈希值，即使数据库文件泄露，攻击者也拿不到可用的 token。校验时把收到的明文 token 做同样的 SHA-256，再按哈希查找。

### 3.4 `visitors` 表（游客）

校外人员单独一张表，和校内账号（`users`）分区管理，`v-` 前缀与 `u-` 不冲突。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `visitor_id` | TEXT PRIMARY KEY | 游客 ID，`v-001` 起 |
| `phone` | TEXT | 手机号，唯一索引 `idx_visitors_phone` |
| `password_hash` | TEXT | PBKDF2-SHA256 加盐哈希（`salt$hash`） |
| `status` | TEXT | `normal` / `disabled`，非 `normal` 不能登录 |
| `created_at` | REAL | 注册时间 |

### 3.5 `visitor_codes` 表（手机验证码）

一个手机号只保留最新一条，重新获取会覆盖旧的。注册与忘记密码共用这张表：
注册要求手机号未注册、重置要求已注册，两条流程互斥，验证码不会串用。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `phone` | TEXT PRIMARY KEY | 手机号 |
| `code` | TEXT | 6 位数字验证码 |
| `attempts` | INTEGER | 已输错次数，达上限即作废 |
| `sent_at` | REAL | 发送时间，用于 60 秒冷却判断 |
| `expires_at` | REAL | 过期时间（发送后 5 分钟） |

### 3.6 `teacher_profiles` 表（教师档案）

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `teacher_id` | TEXT PRIMARY KEY | 工号，如 `t001` |
| `name` | TEXT | 姓名 |
| `title` | TEXT | 职称 |
| `college` | TEXT | 学院 |
| `created_at` | REAL | 创建时间 |

空表时由 `store.ensure_demo_teacher()` 写入一条演示数据（`t001`），后端启动时执行一次，幂等。

**与 `users` 表的关联（2026-11-04）**：两个方向都按「工号」对齐，启动时由 `store.sync_teachers(默认密码)` 幂等补齐：

| 情况 | 处理 |
| --- | --- |
| 有教师账号（`users.role=teacher`）、没有档案 | 补一条 `teacher_profiles`，姓名先用工号占位 |
| 有教师档案、没有账号 | 建一个教师账号，用户名=工号，密码取 `TEACHER_DEFAULT_PASSWORD`（默认 `123456`，演示用） |
| 两边都有 | 不动，避免覆盖真实姓名/职称 |

学生侧是同一个思路，见排课开发文档「登录账号、学生档案、排课学生三者关联」。

### 3.7 `user_avatars` 表（自定义头像）

每个账号最多一张，校内账号（`u-xxx`）和游客（`v-xxx`）共用，按 `user_id` 关联；没记录时回退角色默认图。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `user_id` | TEXT PRIMARY KEY | 账号 ID |
| `stored_path` | TEXT | 文件名，落在 `backend/data/avatars/` 下，形如 `u-001.png` |
| `updated_at` | REAL | 最近一次更换时间 |

---

## 4. 文件详解

### 4.0 `app/database.py`（公共层）

**职责**：整个后端只在这里创建数据库连接，各模块不各自维护路径。

```python
_DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "campus.db"

def database_url() -> str:
    url = os.getenv("APP_DATABASE_URL", "").strip()
    if url:
        return url
    path = Path(os.getenv("APP_DB_PATH", str(_DEFAULT_DB_PATH)))
    return f"sqlite:///{path}"
```

- `parents[1]`：从 `app/database.py` 往上到 `backend/`。
- `APP_DATABASE_URL`：完整连接串，将来换 MySQL 时直接填。
- `APP_DB_PATH`：只改 SQLite 文件路径时用；测试也用它指向临时文件。

```python
def get_engine():
    # 同一个 URL 复用同一个 engine
def get_session() -> Session:
    # 每次调用新建会话，用完需关闭
```

- engine 按 URL 缓存，避免重复创建连接池。
- SQLite 额外传 `check_same_thread=False`，因为 FastAPI 可能在不同线程处理请求。

```python
def init_db() -> None:
    from app.agent import models as agent_models
    from app.auth import models as auth_models
    Base.metadata.create_all(bind=get_engine())
```

- 导入模型后，`Base.metadata` 里才有表定义。
- `create_all()` 只创建不存在的表，已存在的表不会被改动。

```python
def dispose_engines() -> None:
```

- 测试结束时释放连接池，避免 Windows 上临时数据库文件被占用、无法删除。

---

### 4.1 `settings.py`

**职责**：集中定义 token 有效期和 Cookie 属性。

```python
ACCESS_TOKEN_EXPIRE_SECONDS = 15 * 60          # access：15 分钟
REFRESH_TOKEN_EXPIRE_SECONDS = 7 * 24 * 3600   # refresh：7 天
```

- 两个有效期分开配置：access 短、refresh 长，这是双令牌设计的基础。
- 7 天是"滑动过期"的窗口，每次刷新会重新从当前时刻计算。

```python
REFRESH_COOKIE_NAME = "campus_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"
```

- `REFRESH_COOKIE_NAME`：Cookie 键名。
- `REFRESH_COOKIE_PATH`：Cookie 只在 `/api/v1/auth` 下发送。作用是把长期凭证的影响范围缩到鉴权接口，普通业务请求不会携带它。
- ⚠️ 删除 Cookie 时必须使用相同的 `path`，否则浏览器不会删除。

```python
def cookie_secure() -> bool:
    return os.getenv("COOKIE_SECURE", "0") == "1"
```

- 本地开发走 `http`，`Secure` 必须关闭，否则浏览器不会保存 Cookie。
- 部署到 HTTPS 时设置 `COOKIE_SECURE=1`。

```python
VISITOR_CODE_TTL_SECONDS = 5 * 60        # 验证码有效期 5 分钟
VISITOR_CODE_COOLDOWN_SECONDS = 60       # 同一手机号重发间隔
VISITOR_CODE_MAX_ATTEMPTS = 5            # 连续输错上限，达到即作废
```

- 游客验证码的三条策略（注册与忘记密码共用），暂不开放环境变量。

```python
def sms_provider() -> str:   # 缺省 mock
def sms_mock() -> bool:      # provider == "mock"
```

- `SMS_PROVIDER=mock` 时不真发短信：验证码写日志（warning 级别，默认配置下可见），同时放在响应 `mock_code` 里返回，方便演示。
- 接真实短信时改成 `aliyun` 等，并把 `service._deliver_code()` 换成服务商 SDK 调用，其余逻辑不动。

```python
def avatar_dir() -> Path:      # 默认 backend/data/avatars
def avatar_max_mb() -> int:    # 默认 2，允许 1-10
```

- 头像文件目录与大小上限，可通过 `AVATAR_DIR` / `AVATAR_MAX_MB` 覆盖。

---

### 4.2 `models.py`

**职责**：定义两张 token 表，类似 Django 的 `models.py`。

```python
class _TokenColumns:
    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
```

- `_TokenColumns` 是两张表共用的字段定义，避免重复写。
- `token_hash` 作为主键：token 全局唯一，且天然去重。

```python
class AccessToken(_TokenColumns, Base):
    __tablename__ = "access_tokens"
    __table_args__ = (Index("idx_access_expires", "expires_at"),)

class RefreshToken(_TokenColumns, Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (Index("idx_refresh_expires", "expires_at"),)
```

- 在 `expires_at` 上建索引：清理过期记录时按时间范围删除，避免全表扫描。
- 两张表字段相同但分开建：访问频率、清理策略不同，也方便未来各自扩展。

---

### 4.3 `store.py`

**职责**：所有与 token 数据相关的读写，其他文件不直接操作数据库。

#### `hash_token(raw)`

```python
return hashlib.sha256(raw.encode("utf-8")).hexdigest()
```

- 单向哈希，不可逆。
- 所有 token 入库前都必须经过它。

#### `new_token()`

```python
return secrets.token_urlsafe(32)
```

- 用 `secrets` 而不是 `random`：密码学安全的随机源。
- `token_urlsafe` 生成适合放进 URL / Cookie 的字符串。

#### 会话的使用方式

```python
with get_session() as db:
    db.add(...)
    db.commit()
```

- 每次操作开一个会话，`with` 结束时自动关闭。
- 显式 `commit()`：写操作必须提交才生效。
- 不同请求之间不共享会话，避免线程问题。

#### `_insert_access()` / `_insert_refresh()`

- 生成明文 token → 哈希入库 → **返回明文**。
- 明文只交给调用方（写进响应或 Cookie），数据库里永远只有哈希。

#### `create_session(user)`

```python
db.query(AccessToken).filter(AccessToken.expires_at < now).delete()
db.query(RefreshToken).filter(RefreshToken.expires_at < now).delete()
access = _insert_access(db, user, now)
refresh = _insert_refresh(db, user, now)
db.commit()
```

- 登录时顺手清理两张表的过期记录，避免表无限增长。
- 一次事务写两条记录，任一失败都不会留下半套会话。

#### `verify_access_token(raw)`

- 空 token → `None`。
- 按哈希查不到 → `None`。
- 已过期 → 删除该行并返回 `None`（惰性清理）。
- 有效 → 返回 `{user_id, username, role}`。

#### `rotate_refresh_token(raw)`

```python
row = db.get(RefreshToken, token_hash)
if row is None or row.expires_at < now:
    return None

db.delete(row)
access = _insert_access(db, user, now)
refresh = _insert_refresh(db, user, now)
```

- **轮换**：旧的 refresh token 用过一次就删除，不能重放。
- 新 refresh 的过期时间 = 当前时间 + 7 天，所以只要在 7 天内使用过，窗口就会一直往后延。
- 返回三元组 `(access, refresh, user)`，无效时返回 `None`。

#### `revoke_refresh_token(raw)` / `revoke_access_token(raw)`

- 登出时调用，直接删除对应记录。
- 空参数直接返回，方便调用方不做额外判断。

---

### 4.4 `security.py`

**职责**：HTTP 层与 token 之间的胶水，包括 Cookie 读写和当前用户解析。

#### `set_refresh_cookie(response, token)`

```python
response.set_cookie(
    key=settings.REFRESH_COOKIE_NAME,
    value=token,
    max_age=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
    httponly=True,
    samesite="lax",
    secure=settings.cookie_secure(),
    path=settings.REFRESH_COOKIE_PATH,
)
```

- `max_age`：持久 Cookie，关闭浏览器后仍然存在，这是"记住我"的关键。
- `httponly=True`：前端 JS 无法读取，降低 XSS 窃取风险。
- `samesite="lax"`：跨站 POST 不携带该 Cookie，缓解 CSRF。
- `path`：只在鉴权接口下发送。

#### `clear_refresh_cookie(response)`

- 下发一个过期时间为 0 的同名 Cookie，让浏览器删除它。
- `path` 必须与设置时一致。

#### `get_bearer_token(request)`

```python
header = request.headers.get("Authorization", "")
if header.lower().startswith("bearer "):
    return header[7:].strip() or None
```

- 大小写不敏感，符合常用 HTTP 习惯。
- 没有或格式不对时返回 `None`，由调用方决定如何处理。

#### `get_current_user(request)`

- 组合 `get_bearer_token` + `store.verify_access_token`。
- 将来其他模块需要鉴权时，直接加这个依赖即可，不需要重复写 token 解析。

---

### 4.5 `service.py`

**职责**：账号校验能力，不依赖 FastAPI，可被 HTTP 路由或其他调用方复用。

#### 账号来源：`users` 表

账号不再写死在代码里，改为存在 `users` 表（`user_id`、`username`、`password_hash`、`role`、`created_at`）。空库首次登录时会自动写入初始账号（密码均为 `123456`）：

| 用户名 | 角色 | user_id |
| --- | --- | --- |
| `admin` | admin | `u-001` |
| `222608854005` | student | `u-003` |

- 密码以 PBKDF2-SHA256 加盐哈希存储（`salt$hash`），库里没有明文
- 新增账号：`store.create_user(username, password, role)`，不用改代码、不用重启
- 学生账号登录后，生成文档时扉页会带上 `student_profiles` 里的姓名 / 学号 / 年级 / 学院

**学生档案表 `student_profiles`**（生成文档扉页用）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `student_id` | TEXT PK | 学号，与 `users.username` 对应 |
| `name` | TEXT | 姓名 |
| `grade` | TEXT | 年级，如 `2026级` |
| `college` | TEXT | 学院 |
| `created_at` | REAL | 创建时间 |

空表时自动写入一条演示档案（学号 `222608854005` / 牛旭东 / 2026级 / 计算机科学与技术学院）；非学生账号查不到档案，生成 Word 时扉页字段留空横线。

#### `authenticate(username, password)`

- 查 `users` 表并校验密码哈希，成功返回标准化用户字典，失败返回 `None`
- **不区分**"账号不存在"和"密码错误"：调用方统一返回"账号或密码错误"，避免暴露账号是否存在

#### 游客相关能力

| 函数 | 说明 |
| --- | --- |
| `send_visitor_code(phone)` | 校验手机号与冷却 → 生成 6 位码 → 覆盖写入 `visitor_codes` → 调 `_deliver_code` 投递；返回有效期信息 |
| `_deliver_code(phone, code)` | 投递验证码。**当前只写日志**，接真实短信时只改这里 |
| `_check_visitor_code(phone, code)` | 校验：无记录 / 已过期 / 错误超限 / 不匹配分别给可读提示；不匹配时 `attempts + 1` |
| `register_visitor(phone, password, code)` | 校验字段 → 查重 → 验码 → 建号 → 作废验证码，返回统一身份 `{user_id, username, role}` |
| `authenticate_visitor(phone, password)` | 查 `visitors` 表校验密码，`status != normal` 直接拒绝 |
| `reset_visitor_password(phone, code, new_password)` | 游客忘记密码：校验字段 → 验码 → 判断是否注册/禁用/与原密码相同 → 改密 → 作废验证码 → 作废该账号全部 token |

游客与校内账号对外统一成 `{user_id, username, role}`，上层模块不需要知道数据来自哪张表。

#### 个人信息相关能力

| 函数 | 说明 |
| --- | --- |
| `change_password(user, old_password, new_password)` | 按角色取密码哈希（游客查 `visitors`，其余查 `users`）校验旧密码，再写入新哈希；旧密码错、新密码不合规或新旧相同都抛 `AuthError(1001)` |
| `save_avatar(user, filename, content)` | 校验扩展名 / 大小 / Pillow 能否打开，写文件到 `avatar_dir()` 并 upsert `user_avatars`；文件名固定为 `<user_id>.<ext>`，换扩展名时删旧文件 |
| `avatar_file(user)` | 返回自定义头像路径；没上传过或文件丢失返回 `None` |

---

### 4.6 `router.py`

**职责**：HTTP 传输层。解析参数、调用下层能力、包装统一响应，不写存储和校验细节。

#### 导入与路由对象

```python
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
```

- 所有接口共享前缀，与契约第 6 节一致。

#### `LoginRequest`

```python
class LoginRequest(BaseModel):
    username: str
    password: str
    login_type: str = "user"   # user = 校内账号，visitor = 游客手机号
```

- 用 pydantic 声明请求体结构。
- `login_type` 决定查哪张表：`user` 查 `users`，`visitor` 查 `visitors`。
- 字段缺失或类型错误时，由 `main.py` 的全局异常处理器统一返回 `{code: 1001}`。

#### `_public_user(user)`

- 白名单式地只返回 `user_id`、`username`、`role`。
- 即使内部用户字典以后增加密码等字段，也不会意外泄露给前端。

#### `POST /login`

流程：

1. 按 `login_type` 分流：`visitor` → `authenticate_visitor()`（查 `visitors`），其余 → `authenticate()`（查 `users`）
2. 失败 → `code=1003`，游客提示"手机号或密码错误"，校内提示"账号或密码错误"
3. 成功 → `store.create_session()` 签发一对 token
4. `security.set_refresh_cookie()` 把 refresh token 写进 HttpOnly Cookie
5. 响应体只返回 access token、有效期、用户信息

关键点：**refresh token 只出现在响应头，不出现在响应体。**

#### `POST /visitor/code`

流程：

1. `send_visitor_code()` 校验手机号格式与 60 秒冷却
2. 生成 6 位验证码并覆盖写入 `visitor_codes`
3. `_deliver_code()` 投递（当前写日志）
4. 返回 `expires_in` / `cooldown`，模拟通道额外返回 `mock_code`

失败一律 `code=1001`（格式不对、发送太频繁）。

**这里故意不判断号码是否已注册**：发码接口是公开可调的，如果它直接回答"已注册 / 未注册"，就成了手机号枚举工具。是否重复留到 `POST /register` 时才提示，代价是已注册用户会白收一条短信。

#### `POST /register`

流程：

1. `register_visitor()` 校验字段 → 查重 → 校验验证码 → 建号
2. 成功后作废验证码，签发 token（与登录一致）
3. 返回 `code=0` 和 `user`（`role` 固定 `visitor`）

失败一律 `code=1001`（手机号不合规、已注册、验证码错误/过期/缺失）。

#### `POST /password`

修改密码（契约 6.8）：

1. 从 token 取当前用户，未登录返回 `code=1002`
2. `change_password()` 校验原密码与新密码规则
3. 成功返回 `code=0`，失败由 `AuthError` 统一翻译成 `code=1001`

#### `POST /password/reset`

游客忘记密码（契约 6.11），不需要登录：

1. `reset_visitor_password()` 校验手机号、新密码规则
2. 校验 6.5 发出的验证码；先验码再报"该手机号未注册"，避免手机号枚举
3. 检查账号状态（禁用拒绝）与新旧密码是否相同
4. 写新密码哈希、作废验证码、`store.revoke_user_tokens()` 让该账号所有旧会话失效
5. 成功返回 `code=0`，前端回登录页用新密码登录

#### `POST /avatar`

上传头像（契约 6.9）：`multipart/form-data`，字段名 `file`；交给 `save_avatar()` 校验并落盘，返回 `updated_at`。

#### `GET /avatar/me`

取当前账号头像（契约 6.10）：

1. 先查 `user_avatars` 里的自定义头像
2. 没有就按角色回退到 `AVATAR_FILES` 里的默认图
3. 都没有（如管理员）返回 `code=1004`

⚠️ 这个路由**必须定义在 `/avatar/{role}` 之前**，否则 `me` 会被当成角色名匹配掉。

#### `POST /refresh`

流程：

1. 从 Cookie 取出 refresh token
2. `store.rotate_refresh_token()` 校验、删除旧的、签发新的一对
3. 失败 → 清除 Cookie 并返回 `code=1002`
4. 成功 → 下发新的 refresh Cookie，响应体返回新的 access token

关键点：每次刷新都会轮换，旧的 refresh token 立即删除。

#### `POST /logout`

流程：

1. 删除 Cookie 中的 refresh token
2. 删除请求头中的 access token
3. 清除浏览器 Cookie

关键点：登出是**服务端作废**，不是只清前端状态。即使有人保存了旧的 access token，删除后也无法再使用。

#### `GET /me`

- 用 access token 查询当前用户。
- 未登录/过期 → `code=1002`；有效 → 返回用户信息。
- 额外带 `profile`：学生查 `student_profiles`、教师查 `teacher_profiles`，管理员与游客为 `null`。个人空间用它显示姓名，而不是学号 / 工号。
- 前端用它判断登录态，也可以给其他模块做权限控制的基础。

---

### 4.7 `tests/test_auth.py`

**职责**：按契约验收场景做接口级测试。

#### fixtures

```python
@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    init_db()
    yield
    dispose_engines()
```

- 每个测试自动使用独立的临时数据库，互不影响。
- 依赖 `database_url()` 每次重新读取环境变量的设计。
- 测试结束释放连接池，避免临时文件被占用。

```python
@pytest.fixture
def client():
    return TestClient(app)
```

- FastAPI 官方测试客户端，可以直接发请求、自动管理 Cookie。

#### 覆盖的场景

| 测试 | 验证内容 |
| --- | --- |
| `test_login_returns_tokens_and_sets_refresh_cookie` | 登录成功、下发 HttpOnly Cookie |
| `test_login_with_wrong_password_returns_1003` | 密码错误 |
| `test_login_missing_field_returns_1001` | 参数缺失 |
| `test_me_with_access_token` | 有效 access token |
| `test_me_without_token_returns_1002` | 未登录 |
| `test_me_with_invalid_token_returns_1002` | 伪造 token |
| `test_refresh_issues_new_access_token_and_rotates` | 刷新成功且旧 token 失效 |
| `test_refresh_without_cookie_returns_1002` | 无 Cookie |
| `test_logout_revokes_refresh_token` | 登出后旧会话失效 |
| `test_session_survives_restart` | 换客户端模拟重启后仍有效 |
| `test_refresh_slides_expiry_window` | 7 天滑动过期 |
| `test_expired_access_token_returns_1002` | access token 过期 |

`tests/test_password_reset.py` 另有 9 条游客忘记密码用例（成功重置、缺码、错码、过期码、未注册、字段不合规、新旧相同、禁用账号、旧会话失效），见 `docs/auth/忘记密码开发文档.md` 第 6 节。

---

### 4.8 `__init__.py`

- 空文件，作用是让 Python 把 `auth` 目录识别为包，从而支持 `from app.auth import ...`。

---

## 5. 完整流程

### 5.1 登录

```
浏览器                         后端
  │  POST /api/v1/auth/login     │
  │ ───────────────────────────> │ authenticate()
  │                              │ create_session() → 数据库
  │ <─────────────────────────── │ Set-Cookie: campus_refresh（HttpOnly）
  │   {token: access, user}      │
  │                              │
  │ access 存内存                │
```

### 5.2 页面刷新后恢复登录

```
页面重新加载 → 内存中的 access 丢失
  │  POST /api/v1/auth/refresh
  │ ───────────────────────────> │ 读 Cookie → 查数据库
  │                              │ 删除旧 refresh，签发新的一对
  │ <─────────────────────────── │ Set-Cookie: 新 refresh
  │   {token: 新 access}         │
```

### 5.3 登出

```
POST /api/v1/auth/logout
  → 删除 refresh token（按 Cookie）
  → 删除 access token（按 Authorization）
  → 下发过期的 Cookie
```

---

## 6. 配置项

| 位置 | 名称 | 默认值 | 说明 |
| --- | --- | --- | --- |
| 环境变量 | `APP_DB_PATH` | `backend/data/campus.db` | SQLite 数据库文件路径 |
| 环境变量 | `APP_DATABASE_URL` | 空 | 完整连接串，设置后优先于 `APP_DB_PATH` |
| 环境变量 | `COOKIE_SECURE` | `0` | HTTPS 部署时设为 `1` |
| `settings.py` | `ACCESS_TOKEN_EXPIRE_SECONDS` | 900 | access 有效期 |
| `settings.py` | `REFRESH_TOKEN_EXPIRE_SECONDS` | 604800 | refresh 有效期（7 天） |

换 MySQL 时只需设置，例如：

```ini
APP_DATABASE_URL=mysql+pymysql://user:password@127.0.0.1:3306/campus_agent
```

模型和查询代码不需要改（需额外安装 MySQL 驱动）。

---

## 7. 注意事项与已知边界

1. **Cookie 按主机名隔离**：`localhost` 和 `127.0.0.1` 的登录态互不相通，排查"登出了还在线"时先看域名。
2. **登出只影响当前会话**：同一账号在其他浏览器/设备上的会话仍然有效。
3. **删除 `campus.db` 会让所有人掉线**：登录会话和聊天记录都在这一个库里，删库等于全部清空。
4. **业务接口目前未强制鉴权**：Agent 的部分接口还没有加 `get_current_user` 依赖，这是演示阶段的策略；收紧时在对应路由加依赖即可。
5. **refresh token 采用"删除式轮换"**：旧 token 用后即删，不支持重放检测；若以后需要识别 token 被盗，可改为保留作废标记并作废整组会话。
6. **改密与重置的会话策略不同**：6.8 修改密码不踢其他设备；6.11 忘记密码会作废该账号全部 token，因为无法确认原密码持有者是谁。
7. **模拟短信下重置有被冒用风险**：`SMS_PROVIDER=mock` 时验证码随响应返回，知道手机号就能重置游客密码，仅限本地演示。
