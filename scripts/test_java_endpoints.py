#!/usr/bin/env python3
"""java_endpoints.py 的最小回归：WebFlux 函数式路由 + 带注解的 record 组件。运行：python3 test_java_endpoints.py"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import java_endpoints as j


def test_collection_contracts(tmp_path):
    (tmp_path / "Item.java").write_text('''
public class Item {
    /** 编号 */ @jakarta.validation.constraints.NotBlank private String sku;
    private static final String DEFAULT = "x";
    private static final String URL = "https://example.test/items";
    public String getSku() { return sku; }
    public boolean equals(Object obj) {
        Item other = (Item) obj;
        if (other == null) return false;
        return true;
    }
    static class Details { private String ignored; }
    @Schema(description = "库存 {件}", example = "https://example.test/stock") private int stock;
}''', encoding="utf-8")
    (tmp_path / "Inventory.java").write_text('''
@RestController
public class Inventory {
    @PostMapping("/items")
    public ResponseEntity<List<Item>> save(@RequestBody(required=false) List<Item> items,
            @RequestHeader("X-Region") String region, @RequestParam(required=false) String q,
            @RequestHeader(defaultValue="1") int page, @RequestParam String name,
            @RequestParam(required = false) String sort) { return null; }
    @PostMapping("/ids")
    public Item find(@RequestBody List<Long> ids) { return null; }
    @GetMapping("/legacy")
    public List legacy() { return null; }
}''', encoding="utf-8")
    repo = j.Repo.load(str(tmp_path))
    save, find, legacy = j.parse_any(repo, repo.resolve("Inventory"))
    assert [(p.name, p.required) for p in save.params] == [
        ("items", False), ("X-Region", True), ("q", False), ("page", False),
        ("name", True), ("sort", False)]
    for fields in (save.params[0].fields, save.ret_fields, find.ret_fields):
        assert [(f.name, f.desc) for f in fields] == [("sku", "编号"), ("stock", "库存 {件}")]
        assert fields[0].required
    assert legacy.ret_type == "List" and not legacy.ret_fields
    assert "TODO: 解析不出字段" in j.to_markdown(legacy, "", "tester", "2026-12-12")

    def examples(ep):
        md = j.to_markdown(ep, "", "tester", "2026-12-12")
        return [json.loads(body) for body in re.findall(r"```json\n(.*?)\n```", md, re.S)]

    item = {"sku": "", "stock": 0}
    assert examples(save) == [[item], [item]]
    assert examples(find) == [[0], item]


def test_markdown_keeps_same_path_methods_and_old_unique_names(tmp_path):
    controller = tmp_path / "Routes.java"
    controller.write_text(
        """
        @RestController
        public class Routes {
            @GetMapping("/stock")
            public String getStock() { return ""; }
            @PostMapping("/stock")
            public String addStock() { return ""; }
            @GetMapping("/stock-get")
            public String getStockLabel() { return ""; }
            @GetMapping("/stock/current")
            public String getCurrentStock() { return ""; }
        }
        """,
        encoding="utf-8",
    )
    out = tmp_path / "docs"
    result = subprocess.run(
        [sys.executable, j.__file__, "md", str(tmp_path), "Routes", "-o", str(out)],
        text=True, capture_output=True, check=True, timeout=5,
    )

    files = {file.name: file.read_text(encoding="utf-8") for file in out.glob("*.md")}
    assert len(files) == 4, result.stdout
    assert "`GET /stock/current`" in files["stock-current.md"]
    assert "`GET /stock-get`" in files["stock-get.md"]
    assert any("`GET /stock`" in content for content in files.values())
    assert any("`POST /stock`" in content for content in files.values())


FILES = {
    "router/DemoRouter.java": '''
@Configuration
public class DemoRouter {
    @Bean
    RouterFunction<ServerResponse> demoRoutes(DemoHandler handler) {
        return RouterFunctions.route().path("/demo", b -> b
                .POST("/create", handler::create)
                // .POST("/commented", handler::create)
                .path("/sub", s -> s.GET("/info", handler::info))
                .build()).build();
    }
    @Bean
    RouterFunction<ServerResponse> legacy(DemoHandler h) {
        return route(RequestPredicates.POST("/legacy/x"), h::create);
    }
}''',
    "handler/DemoHandler.java": '''
public class DemoHandler {
    private final DemoService demoService;
    @Operation(summary = "创建", requestBody = @RequestBody(content = @Content(schema = @Schema(implementation = CreateReq.class))), responses = {
            @ApiResponse(content = @Content(schema = @Schema(implementation = Wrap.Wrap_CreateRsp.class))) })
    public Mono<ServerResponse> create(ServerRequest request) {
        return handleRequest(request, CreateReq.class, demoService::create, "x");
    }
    public Mono<ServerResponse> info(ServerRequest request) {
        return handleRequest(request, CreateReq.class, demoService::info, "y");
    }
}''',
    "service/DemoService.java": '''
public class DemoService {
    public Mono<CreateRsp> create(CreateReq req) { return null; }
    public Mono<?> info(CreateReq req) { return null; }
}''',
    "bean/CreateReq.java": '''
public record CreateReq(@Schema(description = "订单号, 必填") @NotBlank String orderNo, Integer level) {}''',
    "bean/CreateRsp.java": '''
public class CreateRsp { /** 结果 */ private Boolean ok; }''',
    "bean/Wrap.java": '''
public class Wrap<T> {
    @SchemaProperty(name = "data", schema = @Schema(implementation = CreateRsp.class))
    public static class Wrap_CreateRsp {}
}''',
}


def main():
    source = "/** {@code migrateEsRows(rows)} */\n@PostMapping(\"/transfer\")\npublic ResponseEntity<Map<String, Object>> transfer(@RequestParam(\"targetAccount\") String targetAccount) {}"
    method = j.METHOD_RE.search(source)
    assert method and method.group("name") == "transfer"
    assert "String targetAccount" in method.group("params")

    with tempfile.TemporaryDirectory() as d:
        test_collection_contracts(Path(d))
        test_markdown_keeps_same_path_methods_and_old_unique_names(Path(d))
        for rel, src in FILES.items():
            (Path(d) / rel).parent.mkdir(parents=True, exist_ok=True)
            (Path(d) / rel).write_text(src)
        repo = j.Repo.load(d)
        routers = [p for p in j.find_controllers(repo) if p.stem == "DemoRouter"]
        assert routers, "Router 未被 find_controllers 识别"
        eps = {e.path: e for e in j.parse_any(repo, routers[0])}
        assert set(eps) == {"/demo/create", "/demo/sub/info", "/legacy/x"}, eps.keys()
        create = eps["/demo/create"]
        assert (create.http, create.controller, create.method_name, create.doc) == ("POST", "DemoHandler", "create", "创建")
        body = create.params[0]
        assert body.type == "CreateReq" and [(f.name, f.type, f.required, f.desc) for f in body.fields] == [
            ("orderNo", "String", True, "订单号, 必填"), ("level", "Integer", False, "")], body.fields
        assert create.ret_type == "CreateRsp" and create.ret_fields[0].name == "ok"
        assert eps["/demo/sub/info"].http == "GET"
        assert eps["/demo/sub/info"].ret_type == "?"  # Mono<?> 且无 @ApiResponse → 留给人补
        # 传 Handler 类名反查 Router
        assert {e.path for e in j.parse_any(repo, repo.resolve("DemoHandler"), "info")} == {"/demo/sub/info"}
    print("ok")


if __name__ == "__main__":
    main()
