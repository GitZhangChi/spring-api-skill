---
name: spring-api-skill
description: "Inspect Spring MVC and WebFlux routes and generate JSON or Chinese Markdown from Java source. 扫描 Java 源码，列出路由、请求参数和嵌套响应字段。无需编译，也无需启动服务。"
---

# spring-api-skill

Run from the skill directory. Replace sample arguments with user-provided paths or inputs. Resolve relative input paths before changing directories. Ask before overwriting existing files or sharing data externally.

~~~sh
python3 scripts/java_endpoints.py list ./my-service
python3 scripts/java_endpoints.py parse ./my-service ItemController#list
python3 scripts/java_endpoints.py md ./my-service ItemController -o ./docs/items
~~~

Replace ItemController and list with names from your project. Use a fresh output directory. Static inference can miss lambdas, multiple mapping paths, nested classes and generic substitutions. Verify examples and TODOs before sharing. Kotlin is unsupported.

请用项目中的类名和方法名替换示例。生成文档前选择空目录，核对泛型、多个映射路径和推断字段。

Report the result, any output path and limitations. Do not claim success when a command fails.
