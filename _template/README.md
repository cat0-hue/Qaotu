# 新项目骨架（project scaffold）

> 用途：**先定结构、先建目录，再写实现。** 这是 qsim8 从平铺结构迁移到
> `src` 分包后总结出来的模板，避免第二次“先写再搬”。

## 什么时候用

- 新建一个与 `qsim8` 同级的项目、子项目或独立分析包；
- 一个已有目录开始长出多个职责（器件、导出、渲染、CLI、测试混在根目录）；
- 准备把“脚本集合”升级成可导入的包。

## 标准结构

```text
<Project>/
├── __init__.py
├── __main__.py                 # python -m <Project> ...
├── spec.py                     # 唯一参数源（或 config.py）
├── designs/                    # 装配/设计构建
│   └── __init__.py
├── exporters/                  # 导出/IR（网表、GDS、JSON）
│   └── __init__.py
├── toolbox_metal/              # 本领域工具（几何、器件辅助）
│   └── __init__.py
├── toolbox_python/             # 通用小工具/常量
│   └── __init__.py
├── analyses/                   # 统计、画图、后处理
│   └── __init__.py
├── cli/                        # 命令行入口
│   ├── __init__.py
│   └── run.py
├── _gui/                       # 可选：GUI/面板
│   └── __init__.py
├── tests/                      # 测试保持独立，不混进源码包
│   └── __init__.py
├── docs/                       # 说明、评审记录、变量表
│   └── README.md
└── out/                        # 生成物/交付包（与源码分开）
    └── .gitkeep
```

## 四条硬规则

1. **源码、生成物、交付包分开**  
   `out/` 只放会被重新生成的东西（JSON、PNG、日志、建模机脚本）；
   如果某个目录要求“裸目录也能跑”，在骨架说明里写清楚，不要事后拆。

2. **入口只有一处**  
   `__main__.py` 转调 `cli/run.py`；`python -m <Project>` 和
   `python -m <Project>.cli.run` 行为一致。不要再在根目录放一堆 `run_*.py`。

3. **先建 `__init__.py`，再填代码**  
   目录第一次出现时就确定包边界；否则后续 `from .lib import ...`
   会在搬家时全部返工。

4. **迁移必须先列映射**  
   真要搬时：恢复干净基线 → 写 old→new 表 → 加临时 shim → 逐包改 import
   → 跑离线测试。不要边写功能边搬目录。

## 生成骨架

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
..\..\.venv\Scripts\python.exe _template\make_scaffold.py MyProject --root ex-review-scratch
```

生成后先确认：

```bat
set PYTHONPATH=ex-review-scratch
..\..\.venv\Scripts\python.exe -m MyProject define
```

## 建议的下一步顺序

1. 在 `docs/README.md` 写清项目边界、输入输出、谁依赖谁；
2. 在 `spec.py` 放唯一参数源；
3. 先写 `exporters/` 的接口和合同（字段/禁止项）；
4. 再写渲染/分析；
5. 测试在 `tests/`，默认不写产品 `out/`；
6. 需要 GUI 时再加 `_gui/`，并明确“裸 out/ 是否要独立运行”。

参考实例：`src/`（qsim8 的最终结构）。
