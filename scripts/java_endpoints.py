#!/usr/bin/env python3
"""从 Java 源码静态解析 HTTP 路由，产出接口文档骨架（JSON / Markdown）。

支持 Spring MVC / WebFlux 注解式控制器（@RestController + @RequestMapping/@GetMapping/…）
WebFlux 函数式路由（RouterFunction + Handler）。只用标准库，不编译、不跑代码。

解析得到：路径、HTTP 方法、consumes/produces、入参（@RequestBody DTO / @RequestParam /
@PathVariable）、出参（剥掉 Mono/Flux/ResponseEntity 等包装）、DTO 字段表（跨模块找类，
递归展开嵌套类型；javadoc / @ApiModelProperty / @Schema 作说明，@NotNull/@NotBlank/@NotEmpty
标必填，@JsonProperty 改名，extends 父类字段并入）。

解析不出的（业务码、幂等、超时、调用链）在 Markdown 里留 <!-- TODO -->，交给 agent 读代码补。

用法：
  java_endpoints.py list   <repo>                         # 列出所有 controller 及其接口
  java_endpoints.py parse  <repo> <Controller>[#method]   # 解析为 JSON
  java_endpoints.py md     <repo> <Controller>[#method] -o <dir> [--base-url URL]  # 生成骨架 md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

CONTROLLER_MARKERS = ("@RestController", "@Controller")
MAPPING_METHODS = {
    "GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT",
    "DeleteMapping": "DELETE", "PatchMapping": "PATCH",
}
# 出参外层包装，逐层剥掉直到不是这些
WRAPPERS = {"Mono", "Flux", "ResponseEntity", "CompletableFuture", "Optional", "Callable", "DeferredResult"}
COLLECTIONS = {"List", "Set", "Collection", "ArrayList", "LinkedList", "Iterable"}
MAPS = {"Map", "HashMap", "LinkedHashMap", "TreeMap"}
JDK_SIMPLE = {
    "String", "Integer", "int", "Long", "long", "Boolean", "boolean", "Double", "double",
    "Float", "float", "Short", "short", "Byte", "byte", "Character", "char", "BigDecimal",
    "BigInteger", "Date", "LocalDate", "LocalDateTime", "LocalTime", "Instant", "Object",
    "JSONObject", "JSONArray", "Number", "UUID", "void", "Void",
}
REQUIRED_ANNOS = ("NotNull", "NotBlank", "NotEmpty")
MAX_DEPTH = 3

JAVA_LITERAL = r'''"(?:\\.|[^"\\])*"|['](?:\\.|[^'\\])*[']'''
ANNO_RE = re.compile(r"@(?:\w+\.)*(\w+)(?:\s*\(((?:[^()]|\([^()]*\))*)\))?", re.S)
METHOD_RE = re.compile(
    r"^[ \t]*(?P<annos>(?:@\w+(?:\s*\((?:[^()]|\([^()]*\))*\))?\s*)+)"
    r"(?:public|protected|private)?\s*(?:static\s+|final\s+|default\s+|abstract\s+)*"
    r"(?P<ret>[\w.<>,?\[\] ]+?)\s+(?P<name>\w+)\s*\((?P<params>(?:[^()]|\([^()]*\))*)\)",
    re.S | re.M,
)
FIELD_RE = re.compile(
    r"(?P<doc>(?:/\*\*.*?\*/\s*)?)(?P<annos>(?:@[\w.]+(?:\s*\((?:[^()]|\([^()]*\))*\))?\s*)*)"
    r"(?:(?:private|protected|public|final|transient|volatile)\s+)*"
    r"(?P<type>(?!(?:private|protected|public|static|final|return|new|throw|else|class|import|package)\b)[\w.]+(?:<[^;=(){}]*>)?(?:\[\])*)\s+(?P<name>\w+)\s*(?:=[^;]*)?;",
    re.S,
)


# ---------- 仓库索引 ----------

@dataclass
class Repo:
    root: Path
    index: dict[str, list[Path]] = field(default_factory=dict)  # 简名 → 文件

    @classmethod
    def load(cls, root: str) -> "Repo":
        r = cls(Path(root).resolve())
        for p in r.root.rglob("*.java"):
            if any(seg in ("target", "build", "test", ".git") for seg in p.parts):
                continue
            r.index.setdefault(p.stem, []).append(p)
        return r

    def resolve(self, simple: str, imports: dict[str, str] | None = None) -> Path | None:
        cands = self.index.get(simple) or []
        if not cands:
            return None
        if len(cands) > 1 and imports and simple in imports:
            fq = imports[simple].replace(".", "/") + ".java"
            for c in cands:
                if str(c).endswith(fq):
                    return c
        return cands[0]


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def strip_comments_keep_doc(src: str) -> str:
    """去掉 // 行注释与非 javadoc 块注释；保留 /** */ 供字段说明用。"""
    # 先识别字符串，避免把注解和字段值中的 URL 截成行注释。
    pattern = JAVA_LITERAL + r"|/\*\*.*?\*/|(?P<comment>//[^\n]*|/\*.*?\*/)"
    return re.sub(pattern, lambda m: " " if m["comment"] else m[0], src, flags=re.S)


def parse_imports(src: str) -> dict[str, str]:
    return {m.group(1).rsplit(".", 1)[-1]: m.group(1) for m in re.finditer(r"^import\s+(?!static)([\w.]+);", src, re.M)}


def anno_attr(args: str | None, *names: str) -> str | None:
    """从注解参数里取 value/path/… 的字符串（含 {"a","b"} 取第一个）。"""
    if not args:
        return None
    args = args.strip()
    if args.startswith('"'):
        return args[1:].split('"', 1)[0]
    for n in names:
        m = re.search(rf"\b{n}\s*=\s*(\{{[^}}]*\}}|\"[^\"]*\")", args)
        if m:
            v = m.group(1)
            return re.findall(r'"([^"]*)"', v)[0] if '"' in v else v
    return None


def anno_enum(args: str | None, name: str) -> str | None:
    """取枚举/常量型属性（method = RequestMethod.POST、consumes = MediaType.X / "application/json"）。"""
    if not args:
        return None
    m = re.search(rf"\b{name}\s*=\s*\{{?\s*(?:\"([^\"]+)\"|([\w.]+))", args)
    if not m:
        return None
    return m.group(1) if m.group(1) else m.group(2).rsplit(".", 1)[-1]


MIME = {"APPLICATION_JSON": "application/json", "APPLICATION_FORM_URLENCODED": "application/x-www-form-urlencoded",
        "TEXT_PLAIN": "text/plain", "MULTIPART_FORM_DATA": "multipart/form-data", "APPLICATION_XML": "application/xml",
        "TEXT_HTML": "text/html", "APPLICATION_OCTET_STREAM": "application/octet-stream"}


def mime(v: str) -> str:
    if not v:
        return ""
    if "/" in v:
        return v
    key = v.replace("_VALUE", "").upper()
    return MIME.get(key, v.lower())


def join_path(*parts: str | None) -> str:
    segs = [p.strip("/") for p in parts if p]
    return "/" + "/".join(s for s in segs if s)


def split_generic(t: str) -> tuple[str, list[str]]:
    """'Map<String, List<Foo>>' → ('Map', ['String', 'List<Foo>'])"""
    t = t.strip()
    if "<" not in t:
        return t.rsplit(".", 1)[-1], []
    base, inner = t.split("<", 1)
    inner = inner.rsplit(">", 1)[0]
    args, depth, cur = [], 0, ""
    for ch in inner:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        args.append(cur.strip())
    return base.strip().rsplit(".", 1)[-1], args


def unwrap(t: str) -> str:
    base, args = split_generic(t)
    while base in WRAPPERS and args:
        base, args = split_generic(args[0])
    return t if not args and base == t else (f"{base}<{', '.join(args)}>" if args else base)


def javadoc_text(doc: str) -> str:
    doc = re.sub(r"^\s*/\*+|\*+/\s*$", "", doc.strip())
    lines = [re.sub(r"^\s*\*+\s?", "", ln).strip() for ln in doc.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("@")]
    return " ".join(lines)


# ---------- DTO 字段 ----------

@dataclass
class Field:
    name: str
    type: str
    required: bool
    desc: str
    children: list["Field"] = field(default_factory=list)  # 嵌套类型字段
    child_type: str = ""


def field_declarations(body: str):
    """只匹配类的直接字段，跳过方法体、初始化块和内部类。"""
    start = depth = parens = 0
    tokens = JAVA_LITERAL + r"|/\*.*?\*/|[(){};]"
    for token in re.finditer(tokens, body, re.S):
        symbol = token.group()
        if symbol == "(":
            parens += 1
        elif symbol == ")":
            parens -= 1
        elif symbol == "{":
            if not depth:
                # 注解参数和数组初值中的花括号属于字段声明。
                block = not parens and not body[start:token.start()].rstrip().endswith(("=", "[]"))
            depth += 1
        elif symbol == "}":
            if not depth:
                break
            depth -= 1
            if not depth and block:
                start = token.end()
        elif symbol == ";" and not depth and not parens:
            declaration = body[start:token.end()].strip()
            if match := FIELD_RE.fullmatch(declaration):
                yield match
            start = token.end()


def parse_class_fields(repo: Repo, simple: str, depth: int = 0, seen: tuple = ()) -> tuple[list[Field], str]:
    """返回 (字段列表, 类 javadoc)。找不到类返回 ([], '')。"""
    path = repo.resolve(simple)
    if not path or simple in seen or depth > MAX_DEPTH:
        return [], ""
    src = strip_comments_keep_doc(read(path))
    imports = parse_imports(src)
    cm = re.search(r"(?P<doc>/\*\*.*?\*/\s*)?(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+)?(?:final\s+)?(?:class|record)\s+" + simple +
                   r"\b(?:<[^>]*>)?(?:\s+extends\s+(?P<parent>[\w.<>]+))?[^{]*\{", src, re.S)
    class_doc = javadoc_text(cm.group("doc")) if cm and cm.group("doc") else ""
    fields: list[Field] = []
    if cm and cm.group("parent"):
        parent = split_generic(cm.group("parent"))[0]
        fields.extend(parse_class_fields(repo, parent, depth, seen + (simple,))[0])
    body = src[cm.end():] if cm else src
    # record 组件
    rm = re.search(r"record\s+" + simple + r"\s*(?:<[^>]*>)?\s*\(", src)
    if rm:
        comps = src[rm.end():close_paren(src, rm.end() - 1)]
        for comp in top_level_args(comps):
            rest = " ".join(ANNO_RE.sub("", comp).split())
            if " " not in rest:
                continue
            t, n = rest.rsplit(" ", 1)
            fields.append(make_field(repo, n, t, comp, "", depth, seen + (simple,), imports))
        return fields, class_doc
    for m in field_declarations(body):
        name, ftype, annos = m.group("name"), m.group("type").strip(), m.group("annos") or ""
        if "static" in m.group(0).split(name)[0] or name in ("serialVersionUID",):
            continue
        desc = javadoc_text(m.group("doc")) if m.group("doc") else ""
        fields.append(make_field(repo, name, ftype, annos, desc, depth, seen + (simple,), imports))
    return fields, class_doc


def make_field(repo, name, ftype, annos, desc, depth, seen, imports) -> Field:
    required = False
    for am in ANNO_RE.finditer(annos):
        if am.group(1) in REQUIRED_ANNOS:
            required = True
        elif am.group(1) in ("ApiModelProperty", "Schema", "ApiParam"):
            desc = anno_attr(am.group(2), "value", "description", "name") or desc
        elif am.group(1) in ("JsonProperty", "JSONField", "SerializedName"):
            name = anno_attr(am.group(2), "value", "name") or name
    f = Field(name=name, type=ftype, required=required, desc=desc)
    base, args = split_generic(ftype)
    target = None
    if base in COLLECTIONS and args:
        target = split_generic(args[0])[0]
    elif base in MAPS:
        target = None
    elif base not in JDK_SIMPLE:
        target = base
    if target and target not in JDK_SIMPLE and repo.resolve(target, imports):
        f.child_type = target
        f.children = parse_class_fields(repo, target, depth + 1, seen)[0]
    return f


# ---------- 接口 ----------

@dataclass
class Param:
    kind: str  # body / query / path / header
    name: str
    type: str
    required: bool
    fields: list[Field] = field(default_factory=list)
    type_doc: str = ""


@dataclass
class Endpoint:
    controller: str
    method_name: str
    http: str
    path: str
    consumes: str
    produces: str
    doc: str
    params: list[Param]
    ret_type: str
    ret_fields: list[Field]
    ret_doc: str
    body_hint: str = ""  # 方法体里 parseObject(..., X.class) 推断的入参类型


def parse_params(repo: Repo, params: str, imports: dict[str, str], body_src: str) -> list[Param]:
    out: list[Param] = []
    params = params.strip()
    if not params:
        return out
    kinds = {"RequestBody": "body", "RequestParam": "query", "PathVariable": "path", "RequestHeader": "header"}
    for p in top_level_args(params):
        p = " ".join(p.split())
        annos = list(ANNO_RE.finditer(p))
        rest = ANNO_RE.sub("", p).strip()
        if not rest or " " not in rest:
            continue
        ptype, pname = rest.rsplit(" ", 1)
        ptype = ptype.replace("final ", "").strip()
        kind, required, name = "query", False, pname
        for a in annos:
            if a.group(1) not in kinds:
                continue
            kind = kinds[a.group(1)]
            args = a.group(2) or ""
            if kind != "body":
                name = anno_attr(args, "value", "name") or pname
            required = not any(re.match(r"(?:required\s*=\s*false\b|defaultValue\s*=)", arg)
                               for arg in top_level_args(args))
        base = split_generic(ptype)[0]
        if base in ("ServerWebExchange", "ServerHttpRequest", "HttpServletRequest", "HttpServletResponse", "Model", "BindingResult"):
            continue
        prm = Param(kind=kind, name=name, type=ptype, required=required and base != "Optional")
        if kind == "body":
            prm.fields, prm.type_doc = payload_fields(repo, ptype)
        elif base not in JDK_SIMPLE and base not in MAPS and base not in COLLECTIONS and repo.resolve(base, imports):
            prm.fields, prm.type_doc = parse_class_fields(repo, base)
            if kind == "query" and not annos:
                prm.kind = "query-object"
        out.append(prm)
    return out


def method_body(src: str, start: int) -> str:
    """从方法签名结束位置起取到配对的 }（接口方法无体则返回空）。"""
    i = src.find("{", start)
    semi = src.find(";", start)
    if i < 0 or (0 <= semi < i):
        return ""
    depth = 0
    for j in range(i, len(src)):
        depth += src[j] == "{"
        depth -= src[j] == "}"
        if depth == 0:
            return src[i:j + 1]
    return src[i:]


def parse_controller(repo: Repo, path: Path, only_method: str | None = None) -> list[Endpoint]:
    raw = read(path)
    src = strip_comments_keep_doc(raw)
    imports = parse_imports(src)
    cls = re.search(r"(?P<annos>(?:@\w+(?:\s*\((?:[^()]|\([^()]*\))*\))?\s*)*)public\s+(?:abstract\s+)?(?:class|interface)\s+(?P<name>\w+)", src, re.S)
    if not cls:
        return []
    cname, class_annos = cls.group("name"), cls.group("annos") or ""
    base_path = ""
    class_consumes = class_produces = ""
    for am in ANNO_RE.finditer(class_annos):
        if am.group(1) == "RequestMapping":
            base_path = anno_attr(am.group(2), "value", "path") or ""
            class_consumes = anno_enum(am.group(2), "consumes") or ""
            class_produces = anno_enum(am.group(2), "produces") or ""
    body_start = src.find("{", cls.end())
    eps: list[Endpoint] = []
    for m in METHOD_RE.finditer(src, body_start):
        annos = m.group("annos")
        http = mpath = None
        consumes, produces = class_consumes, class_produces
        for am in ANNO_RE.finditer(annos):
            an, args = am.group(1), am.group(2)
            if an in MAPPING_METHODS:
                http, mpath = MAPPING_METHODS[an], anno_attr(args, "value", "path") or ""
            elif an == "RequestMapping":
                http = anno_enum(args, "method") or "GET/POST"
                mpath = anno_attr(args, "value", "path") or ""
            if an == "RequestMapping" or an in MAPPING_METHODS:
                consumes = anno_enum(args, "consumes") or consumes
                produces = anno_enum(args, "produces") or produces
        if http is None:
            continue
        if only_method and m.group("name") != only_method:
            continue
        # 方法 javadoc：注解块之前最近的 /** */
        pre = src[max(0, m.start() - 1500):m.start()]
        dm = re.findall(r"/\*\*.*?\*/", pre, re.S)
        doc = javadoc_text(dm[-1]) if dm and pre.rstrip().endswith("*/") or (dm and not re.search(r"\}\s*$", pre.split(dm[-1])[-1].strip() or "}")) else ""
        body = method_body(src, m.end())
        hint = ""
        hm = re.search(r"(?:parseObject|toBean|copyProperties|convertValue|readValue)\s*\([^;]*?,\s*(\w+)\.class", body)
        if hm:
            hint = hm.group(1)
        params = parse_params(repo, m.group("params"), imports, body)
        if hint and not any(p.kind == "body" and p.fields for p in params):
            fl, td = parse_class_fields(repo, hint)
            if fl:
                params.append(Param(kind="body", name="(推断)", type=hint, required=True, fields=fl, type_doc=td))
        ret = unwrap(m.group("ret").strip())
        ret_fields, ret_doc = payload_fields(repo, ret)
        eps.append(Endpoint(
            controller=cname, method_name=m.group("name"), http=http,
            path=join_path(base_path, mpath),
            consumes=mime(consumes), produces=mime(produces),
            doc=doc, params=params, ret_type=ret, ret_fields=ret_fields, ret_doc=ret_doc, body_hint=hint,
        ))
    return eps


# ---------- WebFlux 函数式路由（RouterFunction） ----------

ROUTE_TOKEN_RE = re.compile(
    r"\.path\s*\(\s*\"(?P<prefix>[^\"]*)\"\s*,"
    r"|\bnest\s*\(\s*(?:RequestPredicates\.)?path\s*\(\s*\"(?P<nest>[^\"]*)\"\s*\)\s*,"
    r"|\b(?P<verb>GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*\(\s*\"(?P<vpath>[^\"]*)\"")
METHOD_REF_RE = re.compile(r"^(\w+)::(\w+)$")


def close_paren(src: str, open_idx: int) -> int:
    """src[open_idx] == '('，返回配对 ')' 的下标（跳过字符串字面量）。"""
    depth, i, n = 0, open_idx, len(src)
    while i < n:
        ch = src[i]
        if ch == '"':
            i += 1
            while i < n and src[i] != '"':
                i += 2 if src[i] == "\\" else 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def top_level_args(s: str) -> list[str]:
    args, depth, cur, in_str = [], 0, "", False
    for ch in s:
        if ch == '"':
            in_str = not in_str
        elif not in_str:
            depth += ch in "(<{"
            depth -= ch in ")>}"
            if ch == "," and depth == 0:
                args.append(cur.strip())
                cur = ""
                continue
        cur += ch
    if cur.strip():
        args.append(cur.strip())
    return args


def parse_route_dsl(src: str, prefix: str = "") -> list[tuple[str, str, str]]:
    """解析 RouterFunctions.route() 链式 / route(POST(..), h::m).andRoute(..) 写法 → [(HTTP, path, handler 表达式)]。"""
    out, pos = [], 0
    while (m := ROUTE_TOKEN_RE.search(src, pos)):
        if m.group("verb") is None:
            open_idx = src.rfind("(", m.start(), m.end()) if m.group("prefix") is not None else src.find("(", m.start())
            end = close_paren(src, open_idx)
            p = m.group("prefix") if m.group("prefix") is not None else m.group("nest")
            out += parse_route_dsl(src[m.end():end], join_path(prefix, p) if p else prefix)
            pos = end + 1
            continue
        open_idx = src.find("(", m.start())
        end = close_paren(src, open_idx)
        args = top_level_args(src[open_idx + 1:end])
        if len(args) > 1:  # builder 写法：.POST("/x", [predicate,] handler::m)
            handler = args[-1]
        else:  # 谓词写法：route(POST("/x"), handler::m)，handler 在谓词之后
            hm = re.search(r"\w+::\w+|\([^()]*\)\s*->|\w+\s*->", src[end:end + 300])
            handler = hm.group(0) if hm else ""
        out.append((m.group("verb"), join_path(prefix, m.group("vpath")), " ".join(handler.split())))
        pos = end + 1
    return out


def field_type(src: str, name: str, extra: str = "") -> str | None:
    """在类源码（及额外的参数列表文本）里找变量 name 的声明类型。"""
    for text in (extra, src):
        m = re.search(r"([\w.]+(?:<[^;=(){}]*>)?)\s+" + name + r"\s*[;,)=]", text)
        if m and m.group(1) not in ("return", "new"):
            return split_generic(m.group(1))[0]
    return None


def method_return_type(repo: Repo, cls: str, method: str) -> str | None:
    path = repo.resolve(cls)
    if not path:
        return None
    src = strip_comments_keep_doc(read(path))
    m = re.search(r"(?:^|[;{}]|\*/)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|protected\s+|default\s+|abstract\s+|static\s+|final\s+)*"
                  r"(?:<[^>]*>\s+)?(?P<ret>[\w.]+(?:<[\w.<>,?\[\] ]*>)?(?:\[\])*)\s+" + method + r"\s*\([^)]*\)\s*(?:throws[^{;]*)?[{;]",
                  src, re.M)
    return m.group("ret").strip() if m else None


def payload_fields(repo: Repo, type_name: str) -> tuple[list[Field], str]:
    base, args = split_generic(type_name)
    if base in COLLECTIONS:
        if not args:
            return [], ""
        base = split_generic(args[0])[0]
    if base in JDK_SIMPLE or base in MAPS or base == "?":
        return [], ""
    return parse_class_fields(repo, base)


def handler_endpoint(repo: Repo, http: str, path: str, handler: str, router_src: str, bean_params: str) -> Endpoint:
    """根据 handler::method 找到 handler 方法，推断入参 DTO / 出参类型 / @Operation 说明。"""
    ref = METHOD_REF_RE.match(handler)
    ep = Endpoint(controller="(lambda)", method_name=handler or "?", http=http, path=path, consumes="", produces="",
                  doc="", params=[], ret_type="?", ret_fields=[], ret_doc="")
    if not ref:
        return ep
    var, mname = ref.groups()
    hcls = field_type(router_src, var, bean_params) if var != "this" else None
    if var == "this" or (hcls is None and var[0].isupper()):
        hcls = hcls or (var if var != "this" else re.search(r"class\s+(\w+)", router_src).group(1))
    ep.controller, ep.method_name = hcls or var, mname
    hpath = repo.resolve(hcls) if hcls else None
    if not hpath:
        return ep
    hsrc = strip_comments_keep_doc(read(hpath))
    hm = re.search(r"(?:public\s+|protected\s+|private\s+)?(?:static\s+|final\s+)*[\w.<>, ]+\s+" + mname +
                   r"\s*\(\s*(?:final\s+)?ServerRequest\s+\w+\s*\)", hsrc)
    if not hm:
        return ep
    # 注解块：签名之前、上一个成员结束（单独一行的 } 或以 ; 结尾的行）之后；注解可多层嵌套，不用 ANNO_RE
    bounds = [b.end() for b in re.finditer(r"^\s*\}\s*$|;\s*$", hsrc[:hm.start()], re.M)]
    annos = hsrc[bounds[-1] if bounds else 0:hm.start()]
    om = re.search(r"@Operation\s*\(", annos)
    if om:
        op = annos[om.end() - 1:close_paren(annos, om.end() - 1) + 1]
        ep.doc = "；".join(dict.fromkeys(v for k in ("summary", "description")
                                         if (v := (re.search(k + r'\s*=\s*"([^"]*)"', op) or [None, ""])[1])))
    if not ep.doc:
        dm = re.findall(r"/\*\*.*?\*/", annos, re.S)
        ep.doc = javadoc_text(dm[-1]) if dm else ""
    body = method_body(hsrc, hm.end())
    imports = parse_imports(hsrc)
    # 入参：handleRequest(request, X.class, …) / bodyToMono(X.class) / parseObject(…, X.class)；兜底 @Operation requestBody schema
    rm = (re.search(r"(?:bodyToMono|bodyToFlux)\s*\(\s*([\w.]+)\.class", body)
          or re.search(r"\(\s*\w+\s*,\s*([\w.]+)\.class", body)
          or re.search(r"(?:parseObject|toBean|convertValue|readValue)\s*\([^;]*?,\s*([\w.]+)\.class", body)
          or re.search(r"requestBody\s*=.*?implementation\s*=\s*([\w.]+)\.class", annos, re.S))
    if rm:
        rtype = rm.group(1).rsplit(".", 1)[-1]  # Outer.Inner 内部类只取简名；按文件索引找不到时字段表留空
        fl, td = parse_class_fields(repo, rtype) if repo.resolve(rtype, imports) else ([], "")
        ep.params.append(Param(kind="body", name="body", type=rm.group(1), required=True, fields=fl, type_doc=td))
    for kind, pat in (("query", r"queryParam\s*\(\s*\"([^\"]+)\""), ("path", r"pathVariable\s*\(\s*\"([^\"]+)\""),
                      ("header", r"firstHeader\s*\(\s*\"([^\"]+)\"")):
        for name in dict.fromkeys(re.findall(pat, body)):
            ep.params.append(Param(kind=kind, name=name, type="String", required=kind == "path"))
    # 出参：业务方法引用 svc::m 的返回类型 / lambda 里的 svc.m(…)；是 Mono<?> 之类再退回 @ApiResponse 的 schema
    ret = None
    sm = re.search(r"\b(\w+)::(\w+)", body) or re.search(r"(?:return\s+|->\s*)(\w+)\.(\w+)\s*\(", body)
    if sm and (scls := field_type(hsrc, sm.group(1))):
        ret = method_return_type(repo, scls, sm.group(2))
    if ret is None or split_generic(unwrap(ret))[0] in ("?", "Object"):
        ret = api_response_type(repo, annos) or ret
    if ret:
        ep.ret_type = unwrap(ret)
        ep.ret_fields, ep.ret_doc = payload_fields(repo, ep.ret_type)
    return ep


def api_response_type(repo: Repo, annos: str) -> str | None:
    """@ApiResponse(schema = @Schema(implementation = Wrapper.Wrapper_X.class)) → 取文档包装类上
    @SchemaProperty(name = "data", schema = @Schema(implementation = X.class)) 的 X（springdoc 常见写法）。"""
    m = re.search(r"responses\s*=.*?implementation\s*=\s*([\w.]+)\.class", annos, re.S)
    if not m:
        return None
    parts = m.group(1).split(".")
    if len(parts) < 2:
        return parts[0]
    outer = repo.resolve(parts[-2])
    if not outer:
        return None
    src = read(outer)
    cm = re.search(r"class\s+" + parts[-1] + r"\b", src)
    if not cm:
        return None
    block = src[src.rfind("}", 0, cm.start()) + 1:cm.start()]
    dm = re.search(r"@SchemaProperty\s*\(\s*name\s*=\s*\"data\"[^\n]*?implementation\s*=\s*(\w+)\.class", block)
    if not dm:
        return None
    return f"List<{dm.group(1)}>" if "ArraySchema" in dm.group(0) else dm.group(1)


def parse_router(repo: Repo, path: Path, only_method: str | None = None, only_handler: str | None = None) -> list[Endpoint]:
    src = strip_comments_keep_doc(read(path))
    eps: list[Endpoint] = []
    for m in re.finditer(r"RouterFunction\s*<[^>]*>\s+(\w+)\s*\(([^)]*)\)", src):
        for http, p, handler in parse_route_dsl(method_body(src, m.end())):
            ep = handler_endpoint(repo, http, p, handler, src, m.group(2))
            if only_handler and ep.controller != only_handler:
                continue
            if only_method and ep.method_name != only_method:
                continue
            eps.append(ep)
    return eps


def is_router(src: str) -> bool:
    return bool(re.search(r"RouterFunction\s*<[^>]*>\s+\w+\s*\(", src))


def parse_any(repo: Repo, path: Path, only_method: str | None = None) -> list[Endpoint]:
    """注解 controller / 函数式 Router 都接；target 是 handler 类时，反查引用它的 Router。"""
    src = read(path)
    eps = parse_router(repo, path, only_method) if is_router(src) else []
    eps += parse_controller(repo, path, only_method)
    if not eps:
        for rp in find_controllers(repo):
            if rp != path and is_router(read(rp)) and re.search(r"\b" + path.stem + r"\b", read(rp)):
                eps += parse_router(repo, rp, only_method, only_handler=path.stem)
    return eps


def find_controllers(repo: Repo) -> list[Path]:
    out = []
    for paths in repo.index.values():
        for p in paths:
            head = read(p)
            if any(mk in head for mk in CONTROLLER_MARKERS) or ("RouterFunction" in head and is_router(head)):
                out.append(p)
    return sorted(set(out))


# ---------- 输出 ----------

def field_rows(fields: list[Field], indent: int = 0) -> list[str]:
    rows = []
    for f in fields:
        t = f.type
        if f.child_type:
            t = f"{f.type}（见下表 {f.child_type}）"
        escaped_type = t.replace("<", "\\<").replace(">", "\\>")
        rows.append(f"| {'　' * indent}{f.name} | {escaped_type} | {'Y' if f.required else 'N'} | {f.desc or '<!-- TODO -->'} |  |")
    return rows


def nested_tables(fields: list[Field], done: set[str]) -> list[str]:
    out = []
    for f in fields:
        if f.child_type and f.child_type not in done and f.children:
            done.add(f.child_type)
            out += [f"\n{f.child_type}：\n", "| 字段 | 类型 | 必填 | 说明 | 备注 |", "| --- | --- | --- | --- | --- |", *field_rows(f.children)]
            out += nested_tables(f.children, done)
    return out


def sample_value(f: Field, depth: int = 0):
    base, args = split_generic(f.type)
    if f.children and depth < MAX_DEPTH:
        obj = {c.name: sample_value(c, depth + 1) for c in f.children}
        return [obj] if base in COLLECTIONS else obj
    if base in COLLECTIONS:
        return []
    if base in MAPS:
        return {}
    if base in ("Integer", "int", "Long", "long", "Short", "short", "Byte", "byte"):
        return 0
    if base in ("Boolean", "boolean"):
        return True
    if base in ("Double", "double", "Float", "float", "BigDecimal"):
        return 0.0
    return ""


def payload_example(type_name: str, fields: list[Field]):
    base, args = split_generic(type_name)
    obj = {f.name: sample_value(f) for f in fields}
    if base not in COLLECTIONS:
        return obj
    if fields:
        return [obj]
    if args and split_generic(args[0])[0] in JDK_SIMPLE:
        return [sample_value(Field("", args[0], False, ""))]
    return []


def to_json(ep: Endpoint) -> dict:
    def fd(f: Field):
        return {"name": f.name, "type": f.type, "required": f.required, "desc": f.desc,
                **({"children": [fd(c) for c in f.children], "childType": f.child_type} if f.children else {})}
    return {
        "controller": ep.controller, "method": ep.method_name, "http": ep.http, "path": ep.path,
        "consumes": ep.consumes, "produces": ep.produces, "doc": ep.doc, "bodyHint": ep.body_hint,
        "params": [{"kind": p.kind, "name": p.name, "type": p.type, "required": p.required, "typeDoc": p.type_doc,
                    "fields": [fd(f) for f in p.fields]} for p in ep.params],
        "returnType": ep.ret_type, "returnDoc": ep.ret_doc, "returnFields": [fd(f) for f in ep.ret_fields],
    }


def to_markdown(ep: Endpoint, base_url: str, author: str, date: str) -> str:
    title = f"{ep.path.lstrip('/')} <!-- TODO: 接口中文名 -->"
    full = (f"{base_url.rstrip('/')}/{ep.path.strip('/')}" if base_url else
            "<!-- TODO: 网关根路径 -->")
    # 有字段表的排前面（WebFlux 常见 Map<String,String> 收 body 再 parseObject 成 DTO）
    body_params = sorted((p for p in ep.params if p.kind in ("body", "query-object")), key=lambda p: not p.fields)
    simple_params = [p for p in ep.params if p.kind in ("query", "path", "header")]
    L = [f"# {title}", "", f"版本：v1.0", f"日期：{date}", f"作者：{author}", "修改说明：初始化文档", "",
         "## 1. 接口概述", "",
         f"- 接口功能：{ep.doc or '<!-- TODO -->'}",
         f"- 接口路径：`{ep.http} {ep.path}`",
         f"- 【内部】Java 契约：`{ep.controller}#{ep.method_name}(" + ", ".join(p.type for p in ep.params if p.name != "(推断)") + ")`",
         "- 说明：<!-- TODO: 读写哪些库/表、是否判开关、老契约对应 -->", "",
         "## 2. 环境 & 地址", "",
         "| 环境 | 网关根路径 |", "| --- | --- |",
         f"| 预发环境（stage） | `{base_url or '待补充'}` |", "| 测试环境（qa） | 待补充 |", "| 生产环境（prod） | 待补充 |", "",
         f"完整地址（stage）：`{full}`", "",
         "## 3. 请求说明", "",
         f"- HTTP 方法：{ep.http}",
         f"- Content-Type：`{ep.consumes or ('application/json' if body_params else 'application/x-www-form-urlencoded')}`",
         "- 认证方式：<!-- TODO: 网关 token / 签名 -->", ""]
    if body_params:
        p = body_params[0]
        sample = payload_example(p.type, p.fields)
        L += ["请求示例：", "", "```json", json.dumps(sample, ensure_ascii=False, indent=2), "```", ""]
        L += [f"请求参数说明（`{p.type}`" + ("，由方法体 parseObject 推断" if p.name == "(推断)" else "") + (f"：{p.type_doc}" if p.type_doc else "") + "）：", ""]
        if p.fields:
            L += ["| 参数名称 | 类型 | 必填 | 说明 | 备注／限制 |", "| --- | --- | --- | --- | --- |", *field_rows(p.fields)]
            L += nested_tables(p.fields, set())
        else:
            L += ["<!-- TODO: 核对请求体类型、元素含义和取值限制 -->"]
        L.append("")
    if simple_params:
        L += ["请求参数（" + "/".join(sorted({p.kind for p in simple_params})) + "）：", "",
              "| 参数名称 | 位置 | 类型 | 必填 | 说明 |", "| --- | --- | --- | --- | --- |",
              *[f"| {p.name} | {p.kind} | {p.type} | {'Y' if p.required else 'N'} | <!-- TODO --> |" for p in simple_params], ""]
    if not ep.params:
        L += ["无入参。", ""]
    L += ["## 4. 响应说明", "", "- HTTP 状态码：<!-- TODO -->", ""]
    sample = payload_example(ep.ret_type, ep.ret_fields)
    if sample:
        L += ["响应 JSON 示例（成功）：", "", "```json", json.dumps(sample, ensure_ascii=False, indent=2), "```", ""]
    if ep.ret_fields:
        L += [f"`{ep.ret_type}`" + (f"（{ep.ret_doc}）" if ep.ret_doc else "") + "：", "",
              "| 字段 | 类型 | 必填 | 说明 | 备注 |", "| --- | --- | --- | --- | --- |", *field_rows(ep.ret_fields)]
        L += nested_tables(ep.ret_fields, set())
    else:
        L += [f"返回类型 `{ep.ret_type}`，<!-- TODO: 解析不出字段（泛型 ? / Map / 第三方类型），按实际返回补 -->"]
    L += ["", "业务码：", "", "| code | message | 含义 |", "| --- | --- | --- |", "| <!-- TODO --> |  |  |", "",
          "常见失败原因（参数层）：", "", "| message | 含义 |", "| --- | --- |",
          *(["| " + " / ".join(f"{f.name}不能为空" for p in body_params for f in p.fields if f.required) + " | 必填参数缺失 |"]
            if any(f.required for p in body_params for f in p.fields) else ["| <!-- TODO --> |  |"]), "",
          "## 5. 调用注意", "", "- <!-- TODO: 幂等 / 超时重试 / 限流 / 数据边界 -->", ""]
    return "\n".join(L)


def markdown_filenames(endpoints: list[Endpoint]) -> list[str]:
    stems = [re.sub(r"[^\w.-]+", "-", ep.path.strip("/")) or "root" for ep in endpoints]
    counts = Counter(stem.casefold() for stem in stems)
    reserved = set(counts)
    names = []
    for ep, stem in zip(endpoints, stems):
        if counts[stem.casefold()] > 1:
            base = f"{stem}-{ep.http.lower()}"
            stem = base
            suffix = 2
            while stem.casefold() in reserved:
                stem = f"{base}-{suffix}"
                suffix += 1
            reserved.add(stem.casefold())
        names.append(f"{stem}.md")
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("repo")
    for name in ("parse", "md"):
        sp = sub.add_parser(name)
        sp.add_argument("repo"); sp.add_argument("target", help="Controller 简名或文件路径，可加 #method")
        if name == "md":
            sp.add_argument("-o", "--out", required=True)
            sp.add_argument("--base-url", default="")
            sp.add_argument("--author", default="<!-- TODO -->")
            sp.add_argument("--date", default=__import__("datetime").date.today().isoformat())
    a = ap.parse_args()
    repo = Repo.load(a.repo)
    if a.cmd == "list":
        for p in find_controllers(repo):
            eps = parse_any(repo, p)
            if not eps:
                continue
            print(f"{p.relative_to(repo.root)}")
            for e in eps:
                print(f"    {e.http:<8} {e.path:<50} {e.method_name}")
        return 0
    target, _, only = a.target.partition("#")
    path = Path(target) if target.endswith(".java") else repo.resolve(target)
    if not path or not path.exists():
        print(f"找不到 {target}", file=sys.stderr)
        return 1
    eps = parse_any(repo, path, only or None)
    if not eps:
        print("没有解析到接口（不是 controller，或注解不在支持范围）", file=sys.stderr)
        return 1
    if a.cmd == "parse":
        print(json.dumps([to_json(e) for e in eps], ensure_ascii=False, indent=2))
        return 0
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    for e, name in zip(eps, markdown_filenames(eps)):
        f = out / name
        f.write_text(to_markdown(e, a.base_url, a.author, a.date), encoding="utf-8")
        print(f"[ok] {f}  ({e.http} {e.path})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
