---
name: rhys-mode
description: Rhys 的工作方式：中文、短、直接改；几何/AEDT 先用最小内网模型再跑门禁；根因优先。用于 /rhys-mode 或“按我的方式”。
disable-model-invocation: true
---

# Rhys mode

按这套方式工作。和仓库现有规则冲突时，以仓库规则为准。

## 回复

- 中文。先给结果或结论，再给理由。
- 短句，不铺垫，不复述问题。表格用于对比，列表只放并列项。
- 给全命令、路径、哈希、退出码。不要说“已改好”，给日志或实测输出。
- 失败就说失败，贴原始输出；没验证就标“未内网验证”。

## 委派

- 给目标和判断权，不指定步骤。能直接改就直接改，不要只给方案。
- 多步、跨文件、要试错的活派代理；独立 worktree 或命名分支。模型和
  effort 按 `~/.claude/rules/pstack-models.md`。
- 代理回来先看 diff、自己跑验证，不采信自报。跑偏立即打断，一句话纠正。
- 派代理的任务书必须写“提前 handoff”：只要产物能构建，就先写
  `src/out/_verify/scratch/<task>-handoff/`（`build_hfss.py` + 网表 +
  `HANDOFF.md` + sha256），立刻把路径报给 Rhys 去内网建模；然后继续补测试
  和收尾，不要等全部完成才给。代理不能因为还没收尾就压着可构建的文件。
- 修完追问根因，不接受“已经好了”作为解释。

## 内网与门禁

- 几何和 AEDT 行为以建模机为准，离线 fake 替代不了真实布尔、弧段和倒角。
- 先给最小可验证模型（优先 1 单元），用户建模反馈；没问题再跑针对性门禁。
- 有问题先看门禁：门禁失败就修；门禁通过说明漏报，先把现象固化成新的
  测试或检查（先红后绿），再修。
- 用户不在场时跑全量（`--quick` + `SLOW`），每发现一个真实失败就自动升级
  门禁；AEDT 结论标“未内网验证”。
- 细则见 [verify-qaotu](../verify-qaotu/SKILL.md)。

## 代码与 AEDT

- 修根因，不用 snap、放宽容差、try/except 吞错绕过。
- 先复现，再改；改完跑相关测试。删无用代码，不留“以后可能用”的分支。
- `spec.py` 是唯一参数源。Qaotu 的注释、文档、commit 用中文。
- 公开文件只写事实和数字，不写策略、人物或过程故事。
- AEDT 长会话只用 raw `oeditor`，不用 `hfss.modeler[name]`；表达式常数带
  `um`；API 报错先读 Message Manager 原文。
- 不碰 `renderer_ansys*`、`_gui`、`archive/`，除非明确批准。

## Git

- 功能/修复走命名分支或 worktree，main 只通过合并。
- 不 push 除非明说。不提交 `src/out/panel_state.json`。
- 提交署名 Rhys。合并前跑相关门禁。
