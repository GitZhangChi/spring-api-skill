# Spring API Skill

[English](README.md) · **简体中文**

**`GET /api/books/{id}` 由哪个方法处理？返回对象有哪些字段？** 用 Python 直接扫描 Spring MVC 和 WebFlux 源码，列出路由、导出 JSON，或生成中文 Markdown 接口文档。无需编译 Java 或启动服务。

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)](scripts/java_endpoints.py) [![MIT](https://img.shields.io/badge/license-MIT-24734B)](LICENSE) [![Agent Skill](https://img.shields.io/badge/Agent-SKILL.md-6741A5)](SKILL.md)

| 命令 | 适用场景 | 输出 |
| --- | --- | --- |
| `list` | 在仓库中定位处理方法 | 文件、HTTP 方法、路径、Java 方法 |
| `parse` | 检查单个接口 | 含请求参数与响应字段的 JSON 数组 |
| `md` | 起草待核对的接口文档 | 每个接口一份 Markdown |

## 快速开始

使用 Python 3.10 或更高版本。Python 脚本只依赖标准库。以下命令适用于 Bash 或 Zsh。

~~~sh
git clone https://github.com/GitZhangChi/spring-api-skill.git
cd spring-api-skill
~~~

在临时目录里试一个最小控制器和 DTO。扫描器只读取源码，示例可以省略 import 和构建文件。

~~~sh
demo=$(mktemp -d)
cat > "$demo/BookController.java" <<'JAVA'
@RestController
@RequestMapping("/api/books")
public class BookController {
    @GetMapping("/{id}")
    public Book find(@PathVariable("id") Long id) { return null; }
}
JAVA
cat > "$demo/Book.java" <<'JAVA'
public class Book {
    /** Display title */
    @NotBlank private String title;
}
JAVA
python3 scripts/java_endpoints.py list "$demo"
python3 scripts/java_endpoints.py parse "$demo" 'BookController#find'
python3 scripts/java_endpoints.py md "$demo" BookController -o "$demo/docs"
~~~

路由清单显示了对应的 Java 方法。

~~~text
BookController.java
    GET      /api/books/{id}                                    find
~~~

`returnFields` 的第一项汇总了 Java 类型、`@NotBlank` 约束和 Javadoc 说明。

~~~json
{"name": "title", "type": "String", "required": true, "desc": "Display title"}
~~~

打开命令输出中位于 `$demo/docs` 的文件，检查字段表和示例报文。

## 扫描实际的 Spring Boot 仓库

将路径指向多个 Java 模块的共同根目录，用 `list` 列出的类名和方法名替换示例。`md` 会覆盖同名文件，请使用新目录。

~~~sh
repo=../my-service
python3 scripts/java_endpoints.py list "$repo"
python3 scripts/java_endpoints.py parse "$repo" 'ItemController#find' > endpoint.json
python3 scripts/java_endpoints.py md "$repo" ItemController \
  --base-url https://api.example.org --author "API team" -o "$(mktemp -d)"
~~~

## 静态解析能覆盖哪些情况？

- **路由**。支持注解式控制器和常见的 WebFlux `RouterFunction` 方法引用。Lambda 处理器可能只解析出路径。
- **模型**。[解析器](scripts/java_endpoints.py) 会跟踪 DTO、继承字段以及 `Mono`、`ResponseEntity` 等包装类型。请人工核对泛型实参、内部类和重名类。
- **缺少路由**。索引跳过含 `test`、`target`、`build`、`.git` 目录的路径。目前只解析 Java，多路径映射可能只取第一条。
- **发布文档前**。逐项核对 TODO、示例值、认证规则和错误码。JSON 使用工具自定义结构。

## 作为 Agent 技能使用

支持 [SKILL.md](SKILL.md) 的助手可以直接加载整个仓库。下面以用户级技能目录为例。已克隆仓库时，也可以将现有目录链接到技能目录，保留同级的 `scripts/`。

~~~sh
mkdir -p "$HOME/.agents/skills"
git clone https://github.com/GitZhangChi/spring-api-skill.git "$HOME/.agents/skills/spring-api-skill"
~~~

> 在 `../catalog` 找到 `GET /api/books/{id}` 的处理方法，列出响应字段和无法确认的类型。只读检查，不写文件。

## 测试与反馈

~~~sh
python3 scripts/test_java_endpoints.py
~~~

[提交问题](https://github.com/GitZhangChi/spring-api-skill/issues/new)时请附上操作系统、Python 版本和能够复现问题的最小控制器和 DTO。请先移除隐私信息。

如果这个工具帮你解决了问题，欢迎给项目点个 Star。 · [MIT](LICENSE) © GitZhangChi
