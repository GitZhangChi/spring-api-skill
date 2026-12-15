# spring-api-skill

Inspect Spring MVC and WebFlux routes and generate JSON or Chinese Markdown from Java source.

扫描 Java 源码，列出路由、请求参数和嵌套响应字段。无需编译，也无需启动服务。

## Quick start · 快速开始

Python 3.10+ · Standard library only

~~~sh
git clone https://github.com/GitZhangChi/spring-api-skill.git
cd spring-api-skill
python3 scripts/java_endpoints.py list ./my-service
python3 scripts/java_endpoints.py parse ./my-service ItemController#list
python3 scripts/java_endpoints.py md ./my-service ItemController -o ./docs/items
~~~

Replace ItemController and list with names from your project. Use a fresh output directory. Static inference can miss lambdas, multiple mapping paths, nested classes and generic substitutions. Verify examples and TODOs before sharing. Kotlin is unsupported.

请用项目中的类名和方法名替换示例。生成文档前选择空目录，核对泛型、多个映射路径和推断字段。

## Agent skill · 安装

Clone this repository into your agent's skills directory under the name **spring-api-skill**. The entry point is [SKILL.md](SKILL.md). Keep the scripts directory beside it.

也可以直接使用命令行。以下离线测试无需账号或网络。

~~~sh
python3 scripts/test_java_endpoints.py
~~~

[MIT](LICENSE) © GitZhangChi
