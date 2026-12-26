# X3 离线脚本检查

默认模式检查已保存的脚本能否编译，不请求站点，不调用脚本入口。只在无网络路由、无个人数据的临时 ARMv7 Android 6 模拟器使用。APK 无权限，内含第三方脚本，仅供本次本地检查。请勿分发 APK、签名密钥或工作目录。

## 仅用 Node 还原静态分类数

已保存本轮 `static.json`、`deps/` 和 `checked/` 时，在配置工程根目录使用以下命令。只需要 Node 24 和本地文本缓存，不用 Android SDK、模拟器、Python 或网络。Node 通过 `--expose-internals` 加载随附的 Acorn 语法解析器。

```bash
node --expose-internals audit_tools/scriptcheck/menu.cjs "$WORK" > "$WORK/unix-menu.jsonl"
node --expose-internals --test audit_tools/scriptcheck/menu.test.cjs
```

工具核对已审清单及每个脚本的 SHA-256，只读取本轮的 15 个入口。它把 JS 作为文本解析，不执行规则，不请求远端模块。只计算显式声明且逐项配对、ID 无重复的分类。每行仅写 `id`、入口脚本 `digest`、`status` 和 `groups`，不输出标题、地址或脚本。清单或缓存指纹变化时返回非零退出码。

| 状态 | 本轮条目 | 说明 |
| --- | ---: | --- |
| STATIC_RULE | 11 | 静态规则中的 `class_name` 和 `class_url` |
| STATIC_RULE_ZLIB | 1 | L13-S108 的 Base64 文本经 zlib 解压后有 12 组。解压上限 2 MiB |
| STATIC_HOME | 1 | L05-S005 的首页函数返回字面数组，共 4 组 |
| PYTHON_SKIPPED | 1 | L12-S093 是 Python 脚本，本工具跳过 |
| RULE_AST_ERROR | 1 | L14-S092 已保存的规则检查未通过，没有可核对的规则正文 |

13 个入口共声明 103 组，按入口相加，跨站可能重复。数量与 1 条原始离线结果及 12 条单独的解析绑定诊断相符。动态表达式或字段不匹配记为 `NO_STATIC_MENU`。未还原时 `groups=0`，不能据此断定原站没有分类。静态菜单不说明站点在线、能搜索或能播放。

## 运行

准备好 collect 生成的全新私有工作目录，其中含有 `jars.json`、`packages.json` 和 `deps/`。使用 X3 工程已经缓存的 QuickJS 2.1.0 两个依赖，JDK 17、SDK 33、Build Tools 35.0.0 和 Python 3。依赖、工作目录和 SDK 使用绝对路径，设置 `ANDROID_HOME`，在配置仓库根目录执行

```bash
bash audit_tools/scriptcheck/build.sh "$WORK" "$QUICKJS_AAR" "$QUICKJS_JAR"
python3 audit_tools/scriptcheck/run.py "$WORK" --serial "$ANDROID_SERIAL"
```

`QUICKJS_AAR` 指向 `wrapper-android-2.1.0.aar`，`QUICKJS_JAR` 指向 `wrapper-java-2.1.0.jar`。构建时要求 `$WORK/scriptcheck/assets` 尚不存在，避免误装上次的文件。运行器检查模拟器类型、API 版本、IPv4 和 IPv6 默认路由，并在每次启动前清除本次测试程序的旧记录。

## 记录和限制

每个站点 ID 在 `$WORK/scriptcheck/results.jsonl` 中占一行，包含内容 SHA-256、检测引擎和结果。相同脚本被不同站点引用时，逐条创建独立的 QuickJS 上下文。Android 端重新校验原始字节和 UTF-8 往返一致性。检查只调用 `compileModule`，不加载任何导入，不执行生成的字节码。

| 结果 | 解释 |
| --- | --- |
| MODULE_COMPILED | 入口模块已生成字节码，未检查运行时行为或动态依赖 |
| IMPORT_UNRESOLVED | 编译请求依赖，离线检查未提供该依赖，不能断定脚本存在语法问题 |
| SYNTAX_ERROR | 当前引擎报告语法错误 |
| NO_BYTECODE、COMPILER_ERROR、INVALID_UTF8 | 未获得字节码、编译器报错或编码不符 |
| AST_PARSED、AST_ERROR | 主机 CPython 只解析语法树，未在 Android 加载或执行 Python |

默认编译检查不验证首页、搜索、播放、终端安全性或发布资格。

## 可选的隔离模块复查

默认命令仍只做编译。以下模式仅供无个人数据、无 IPv4 或 IPv6 路由的 Android 6 临时模拟器。Node 24 的内置 Acorn 只读取标准输入解析语法树，Python 使用 `ast.parse`。主机不加载第三方代码。读取 `upstream/`、`deps/`、`packages.json` 和 `jars.json` 后，按审核过的源 ID、角色和完整 URL 顺序校验清单指纹。涉及网盘、地址变更或缺失依赖时，停止对应检查或要求复核。

在仓库根目录执行。使用新的私有工作目录。设置 `X3_JS_LIB` 为 X3 工程 `app/src/main/assets/js/lib` 的绝对路径。

```bash
python3 -m audit_tools.scriptcheck.modules "$WORK" --online "$X3_JS_LIB"
bash audit_tools/scriptcheck/build.sh "$WORK" "$QUICKJS_AAR" "$QUICKJS_JAR" --offline-modules
python3 audit_tools/scriptcheck/run.py "$WORK" --serial "$ANDROID_SERIAL" --offline-modules
```

第一步仅按原地址获取站点明确引用的 JS 规则和静态模块，禁用跳转，不传登录凭据，单文件最多 2 MiB。503 最多按原地址再试一次。两份 `assets://` 文件来自 X3 工程。已有 `fetch.json`、可选的 `retry.json` 和 `checked/` 内容缓存时，跳过第一步可离线复查。

第二步产生 `static.json`，不把缺失模块、需要额外嵌套导入或没有规则正文的脚本放进执行列表。第三步仅运行登记在清单内、依赖齐备的 JS，在独立 QuickJS 上下文调用 `init` 与 `home(false)`。每个站点只可读取内存中已按哈希核对的模块，不提供网络、存储、Android 或 Java 绑定。APK 未申请权限。Service 要求调用者有 Android DUMP 权限。主机脚本仅通过 ADB 安装、启动服务和读取本次私有结果，不切换当前界面，不清除数据。测试 APK、工作目录、脚本和密钥均不得公开分发。

`scriptcheck/offline.jsonl` 每条记录对应一次实际调用。只静态复核的条目查 `static.json`。以下状态均不构成上线依据。

| 状态 | 含义 |
| --- | --- |
| OFFLINE_CLASSES | 首页返回含类型 ID、名称的非空分类，分类可以是静态内容 |
| LOAD_ERROR | 入口或依赖在隔离环境加载失败，无法确认该插件在完整 APP 中的表现 |
| INIT_ERROR、HOME_ERROR | 调用相应函数出错 |
| INIT_NOT_CONFIRMED、HOME_NOT_CONFIRMED | 未观察到异步调用正常结束 |
| HOME_EMPTY | 未返回符合字段条件的分类 |
| IMPORT_UNRESOLVED、RULE_UNRESOLVED | 静态模块或规则缺失，跳过执行 |

`initReturned` 只表示调用有返回。脚本可以自行捕获异常，不能据此断言初始化成功。未调用登录、搜索或播放接口，未验证真实远端内容。

### 区分原始尝试和解析函数诊断

若依赖齐全仍出现 `LOAD_ERROR`，可在同一隔离环境追加一次诊断。运行时保留原始文件名和结果不动。

```bash
python3 audit_tools/scriptcheck/run.py "$WORK" --serial "$ANDROID_SERIAL" --offline-modules --preinstalled --diagnose-parsers
```

该模式只检查有外部规则的模块。X3 的页面解析函数 `pdfh`、`pdfa`、`pd` 改为仅在 QuickJS 内声明，调用即抛错，没有原生接口，也不返回模拟内容。诊断记录单独写入 `scriptcheck/diagnostic.jsonl`，附 `mode=PARSER_DENIAL_DIAGNOSTIC`。正常返回时记录脚本给出的分类数 `homeClasses` 和被拒绝的解析调用数 `deniedCalls`，状态始终是 `DIAGNOSTIC_ONLY`。分类可能完全来自静态规则，诊断不能替代原始核验，不能据此判定片库、搜索或播放可用。

两台独立的临时模拟器可使用同一份私有 APK，在第二台加 `--reverse` 逆序执行。分别保留每台的运行目录，按站点 ID 和内容指纹核对实际返回的记录，未返回的站点仍标待测。
