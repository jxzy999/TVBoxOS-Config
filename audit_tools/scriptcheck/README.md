# X3 离线脚本检查

本工具检查已保存的脚本能否编译，不请求站点，不调用脚本入口。只在无网络路由、无个人数据的临时 ARMv7 Android 6 模拟器使用。APK 无权限，内含第三方脚本，仅供本次本地检查。请勿分发 APK、签名密钥或工作目录。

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

本项不验证首页、搜索、播放、终端安全性或发布资格。
