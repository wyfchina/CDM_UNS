# 项目专用技能目录（`.agents/skills/`）

存放本项目可提交 Git、供团队与 AI 助手复用的专用技能。

## 推荐结构

```text
.agents/skills/
└── <skill-name>/
    ├── SKILL.md          # 技能触发说明、步骤与约束（保持精炼）
    ├── references/       # 按需查阅的规范摘录、字段映射表或长参考材料
    └── scripts/          # 技能配套的只读校验或辅助脚本
```

## 编写约定

- `SKILL.md` 顶部 Frontmatter 的 `description` 需写清「做什么」和「何时触发」。
- 大体积参考文件与示例载荷放入 `references/`，避免把大段静态内容写进 `GEMINI.md`。
- 禁止在技能中硬编码客户现场凭据、特定主机 IP 或绕过批准/环境隔离门槛的逻辑。
