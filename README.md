# Spring API Skill

**English** · [简体中文](README.zh-CN.md)

**Which controller handles `GET /api/books/{id}`, and what does it return?** Scan Spring MVC and WebFlux source with a Python CLI. Get a route list, machine-readable JSON or a Chinese Markdown draft without compiling Java or starting a service.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)](scripts/java_endpoints.py) [![MIT](https://img.shields.io/badge/license-MIT-24734B)](LICENSE) [![Agent Skill](https://img.shields.io/badge/Agent-SKILL.md-6741A5)](SKILL.md)

| Command | Use it to | Output |
| --- | --- | --- |
| `list` | Find handlers across a repository | File, HTTP verb, path and method |
| `parse` | Inspect a single endpoint | JSON array with request parameters and response fields |
| `md` | Draft an API reference for review | One Markdown file per endpoint |

## Quick start

Use Python 3.10+ and Bash or Zsh. The Python scripts use only the standard library.

~~~sh
git clone https://github.com/GitZhangChi/spring-api-skill.git
cd spring-api-skill
~~~

Try a tiny controller and DTO in a temporary folder. The scanner only needs the source text, so this demo skips imports and a build file.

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

The route list shows which Java method to inspect.

~~~text
BookController.java
    GET      /api/books/{id}                                    find
~~~

The first entry in `returnFields` combines the Java type, `@NotBlank` and the Javadoc comment.

~~~json
{"name": "title", "type": "String", "required": true, "desc": "Display title"}
~~~

Open the printed file under `$demo/docs` to review the generated tables and example payload.

## Scan a Spring Boot repository

Point the scanner at the common root of your Java modules. Replace the example controller and method with names from `list`. Use a new output folder because `md` replaces files with matching names.

~~~sh
repo=../my-service
python3 scripts/java_endpoints.py list "$repo"
python3 scripts/java_endpoints.py parse "$repo" 'ItemController#find' > endpoint.json
python3 scripts/java_endpoints.py md "$repo" ItemController \
  --base-url https://api.example.org --author "API team" -o "$(mktemp -d)"
~~~

## How much can you infer from source?

- **Routing.** The [parser](scripts/java_endpoints.py) handles annotated controllers and common WebFlux `RouterFunction` chains with handler method references. Lambda handlers can leave payload details unresolved.
- **Models.** It follows DTOs, inherited fields and common wrappers such as `Mono` and `ResponseEntity`. Check generic type arguments, inner classes and duplicate class names manually.
- **Missing routes.** The index skips paths containing `test`, `target`, `build` or `.git`. Kotlin is unsupported. Multiple paths on one mapping may yield only the first.
- **Before sharing.** Review every TODO, example, authentication rule and error code against the actual service. JSON follows this tool's own schema.

## Use as an agent skill

For agents that read [SKILL.md](SKILL.md), install the whole repository. This example uses the user skills directory. If you already cloned the project, you can link that folder instead. Keep `scripts/` alongside the skill.

~~~sh
mkdir -p "$HOME/.agents/skills"
git clone https://github.com/GitZhangChi/spring-api-skill.git "$HOME/.agents/skills/spring-api-skill"
~~~

> Scan `../catalog` for the handler of `GET /api/books/{id}`. Show the response fields, flag unresolved types and leave the repository unchanged.

## Tests and feedback

~~~sh
python3 scripts/test_java_endpoints.py
~~~

[Open an issue](https://github.com/GitZhangChi/spring-api-skill/issues/new) with your OS, Python version and a minimal controller and DTO that reproduce the issue. Remove private data first.

If this saved you time, a GitHub star helps others find the project. · [MIT](LICENSE) © GitZhangChi
