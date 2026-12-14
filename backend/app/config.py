# 公共配置：全项目统一的常量放这里（端口、前缀、token 有效期等）。
# 各模块从这里取值，不要在自己代码里写死。

# 接口统一前缀（契约里约定所有接口都带 /api/v1）
API_PREFIX = "/api/v1"

# token 有效期（秒），登录接口会用到
TOKEN_EXPIRE_SECONDS = 7200
