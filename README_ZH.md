# api-diff

[English](README.md)

**检测 OpenAPI/Swagger 规范与 JSON 接口响应之间的破坏性变更。**

`api-diff` 是一个轻量级命令行工具，用于对比两个版本的 API，列出所有变更，并判断这些变更对现有客户端是否是**破坏性（breaking）**的。它支持 OpenAPI 3.0 / 3.1 与 Swagger 2.0 的 JSON 规范，也支持 JSON 响应快照或线上 HTTP 接口。

- 纯 Python 3.9+ 标准库实现，**零第三方运行时依赖**
- 两个子命令：`spec`（对比接口契约）与 `response`（对比实际响应）
- 支持 `text`、`markdown`、`json` 三种输出格式
- `--fail-on-breaking` 在发现破坏性变更时以退出码 `1` 结束，非常适合 CI 中的 PR 检查

## 功能特性

- 删除端点 / HTTP 方法、新增端点、废弃标记
- 参数变更（path、query、header、cookie），自动合并路径级与操作级参数
- 请求体变更（OpenAPI 3.x `requestBody`，Swagger 2.0 `in: body` / `formData`）
- 响应变更：状态码、媒体类型、字段、类型、可空性、枚举、嵌套对象与数组元素
- 鉴权要求的收紧与放宽
- 本地 `$ref` 解析（`#/components/...`、`#/definitions/...`、`#/parameters/...`、`#/responses/...`），带循环引用保护，支持 `allOf` 展开
- 响应对比支持本地 JSON 文件或线上 `http(s)://` URL（基于 `urllib`），包含 HTTP 状态码对比与自定义请求头

## 安装

```bash
pip install api-diff
```

或从源码安装：

```bash
git clone https://github.com/Mahoro-Kano/api-diff.git
cd api-diff
pip install .
```

不安装直接运行：

```bash
PYTHONPATH=src python -m api_diff --version
```

## 使用方法

```text
api-diff [-h] [-V] {spec,response} ...

api-diff spec <old> <new> [选项]
api-diff response <old> <new> [选项]
```

### 对比两个 OpenAPI / Swagger 规范

```bash
api-diff spec examples/openapi_v1.json examples/openapi_v2.json
api-diff spec old.json new.json --format markdown > api-changes.md
api-diff spec https://example.com/openapi-v1.json https://example.com/openapi-v2.json --fail-on-breaking
```

### 对比两个 JSON 响应

```bash
# 本地快照
api-diff response examples/response_v1.json examples/response_v2.json

# 线上接口（例如生产环境 vs 预发布环境）
api-diff response https://api.example.com/v1/users https://staging.example.com/v1/users \
  -H "Authorization: Bearer $TOKEN" --timeout 10 --fail-on-breaking

# 两侧使用不同请求头、自定义方法、输出值级别差异
api-diff response https://old.example.com/items https://new.example.com/items \
  --old-header "X-Api-Version: 1" --new-header "X-Api-Version: 2" --method GET --check-values
```

### 选项

| 选项 | 说明 |
| --- | --- |
| `-f, --format {text,markdown,json}` | 输出格式（默认 `text`） |
| `--fail-on-breaking` | 发现破坏性变更时以状态码 `1` 退出 |
| `--only-breaking` | 只显示破坏性变更 |
| `--no-color` | 关闭 ANSI 颜色（设置了 `NO_COLOR` 或标准输出不是终端时也会自动关闭） |
| `-V, --version` | 显示版本号并退出 |

仅 `response` 支持的选项：

| 选项 | 说明 |
| --- | --- |
| `-H, --header 'Key: Value'` | 发送给两个 URL 的请求头（可重复） |
| `--old-header` / `--new-header` | 只发送给旧 / 新 URL 的请求头（可重复） |
| `--method METHOD` | 请求 URL 时使用的 HTTP 方法（默认 `GET`） |
| `--timeout SECONDS` | HTTP 超时时间（默认 `15` 秒） |
| `--check-values` | 同时报告基本类型的值变化（记为非破坏性） |

### 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 执行完成；没有破坏性变更，或未使用 `--fail-on-breaking` |
| `1` | 发现破坏性变更**且**使用了 `--fail-on-breaking` |
| `2` | 命令行参数错误、文件读写错误、JSON/规范无效或网络错误 |

## 输出示例

### text

```text
api-diff OpenAPI/Swagger spec comparison: examples/openapi_v1.json -> examples/openapi_v2.json

BREAKING CHANGES (28)
  x securitySchemes.apiKey  [security.scheme_changed]
      Security scheme 'apiKey' changed 'in' from 'header' to 'query'
  x /orders/{orderId}  [path.removed]
      Endpoint /orders/{orderId} was removed
  x GET /pets > query parameter 'cursor'  [parameter.added_required]
      New required query parameter 'cursor' was added
  ...

NON-BREAKING CHANGES (8)
  + /health  [path.added]
      Endpoint /health was added
  ...

Summary: 28 breaking, 8 non-breaking
```

### markdown

```markdown
# api-diff API response comparison: examples/response_v1.json -> examples/response_v2.json

**Breaking changes detected** - 5 breaking, 3 non-breaking

## Breaking changes (5)

| Location | Code | Description |
| --- | --- | --- |
| `$.items[].id` | `response.array_item_type_changed` | Array element type changed from integer to string |
| `$.items[].owner.email` | `response.field_removed` | Field 'email' was removed from array elements |
```

### json

```json
{
  "kind": "response",
  "old": "examples/response_v1.json",
  "new": "examples/response_v2.json",
  "summary": { "breaking": 5, "non_breaking": 3, "total": 8, "has_breaking": true },
  "changes": [
    {
      "severity": "breaking",
      "code": "response.array_item_type_changed",
      "location": "$.items[].id",
      "message": "Array element type changed from integer to string",
      "old": ["integer"],
      "new": ["string"]
    }
  ]
}
```

## 破坏性变更检测规则

### `spec`：OpenAPI / Swagger

| 类别 | 变更 | 级别 |
| --- | --- | --- |
| 端点 | 删除路径 | 破坏性 |
| 端点 | 已有路径上删除某个 HTTP 方法 | 破坏性 |
| 端点 | 新增路径或方法 | 非破坏性 |
| 端点 | 操作或参数被标记为废弃 | 非破坏性 |
| 参数 | 新增必填参数 | 破坏性 |
| 参数 | 新增可选参数 | 非破坏性 |
| 参数 | 可选参数变为必填 | 破坏性 |
| 参数 | 必填参数变为可选 | 非破坏性 |
| 参数 | 删除参数 | 非破坏性 |
| 参数 | 类型不兼容变更（`string` -> `integer`、`number` -> `integer`） | 破坏性 |
| 参数 | 枚举收窄 | 破坏性 |
| 参数 | 约束收紧（`minimum` 增大、`maximum` 减小、`minLength` 增大、`maxLength` 减小、`pattern` 新增或修改等） | 破坏性 |
| 请求体 | 可选变为必填，或新增必填请求体 | 破坏性 |
| 请求体 | 删除支持的媒体类型 | 破坏性 |
| 请求体 | 新增必填字段 / 可选字段变为必填 | 破坏性 |
| 请求体 | 新增可选字段 | 非破坏性 |
| 请求体 | 字段类型不兼容变更、枚举收窄、约束收紧 | 破坏性 |
| 响应 | 删除响应状态码 | 破坏性 |
| 响应 | 新增响应状态码 | 非破坏性 |
| 响应 | 删除响应媒体类型 | 破坏性 |
| 响应 | 删除字段（包括嵌套对象与数组 `items`） | 破坏性 |
| 响应 | 新增字段 | 非破坏性 |
| 响应 | 字段类型变更 | 破坏性 |
| 响应 | 字段变为可空（3.0 `nullable`、3.1 `type: [..., "null"]`、2.0 `x-nullable`） | 破坏性 |
| 响应 | 字段由必填变为可选 | 破坏性 |
| 响应 | 枚举值被删除或新增 | 破坏性 |
| 鉴权 | 取消匿名访问（现在需要鉴权） | 破坏性 |
| 鉴权 | 删除原先可用的鉴权方案（备选项） | 破坏性 |
| 鉴权 | 新增必需的 OAuth2/OpenID scope | 破坏性 |
| 鉴权 | 安全方案定义变更（`type`、`in`、`name`、`scheme`）或被删除 | 破坏性 |
| 鉴权 | 鉴权放宽 / 允许匿名 / 新增备选方案 | 非破坏性 |

说明：请求侧的 `integer` -> `number` 视为放宽（非破坏性）。鉴权要求按“备选项集合（OR）”进行比较，每个备选项可同时要求多个方案（AND）；`security: []` 以及 `{}` 备选项表示允许匿名访问。

### `response`：JSON 响应

| 变更 | 级别 |
| --- | --- |
| HTTP 状态码变化（仅 URL），例如 `200` -> `500`、`200` -> `404` | 破坏性 |
| 删除字段（包括数组内对象的字段） | 破坏性 |
| 字段类型变更（`true` 识别为布尔值而非整数） | 破坏性 |
| 非空值变为 `null` | 破坏性 |
| 数组元素类型变更 | 破坏性 |
| 新增字段 | 非破坏性 |
| `null` 变为具体值 | 非破坏性 |
| 基本类型的值变化（仅在使用 `--check-values` 时报告） | 非破坏性 |

## GitHub Actions PR 检查

当 API 契约引入破坏性变更时让 PR 检查失败：

```yaml
name: API compatibility

on:
  pull_request:
    paths: ["openapi.json"]

jobs:
  api-diff:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 安装 api-diff
        run: pip install api-diff

      - name: 获取基准分支的规范
        run: git show origin/${{ github.base_ref }}:openapi.json > /tmp/openapi-base.json

      - name: 检查破坏性变更
        run: api-diff spec /tmp/openapi-base.json openapi.json --format markdown --fail-on-breaking >> "$GITHUB_STEP_SUMMARY"
```

## Python API

```python
import json
from api_diff import diff_specs, diff_responses

old = json.load(open("examples/openapi_v1.json"))
new = json.load(open("examples/openapi_v2.json"))
result = diff_specs(old, new)
print(result.has_breaking, len(result.breaking_changes))
```

## 已知限制

- 规范输入必须是 JSON（YAML 规范请先转换为 JSON）。
- 只解析本地 `$ref` 引用；外部/远程引用不会被解析。
- 响应对比根据实际观察到的数据结构推断，某个快照中未出现的字段无法检查。

## 开发

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

参见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE) © 2026 api-diff contributors
