# LichTV 版本控制

LichTV使用独立产品版本，不改变FastVideo Python包的版本。用户指定的当前版本1.0记为 `1.0.0`，对应本次PDF改造前的功能基线。

## 版本规则

- `主版本.次版本.修订号`：不兼容升级增加主版本，新功能增加次版本，仅修复问题增加修订号。
- 每次迭代先登记需求，再在更新日志中列出新增、修复、验证结果和限制；已发布记录不覆盖，修正另记版本。
- 产品版本记录在 `examples/deployment/zealman_gateway/product-version.json`。
- Git提交保存代码快照，产品标签使用 `lichtv/v<版本>`。缓存构建哈希与产品版本分开，保留发布目录及回退记录。
- Git提交和标签不能包含账号密码、SSH私钥、商户配置、真实模型API密钥、数据库或私有工作流模板。
- 发布前跑适用回归、浏览器验收和pre-commit；发布后核对版本、服务状态、账号余额及订单。仅回退代码，不恢复旧账本覆盖新交易。
- 多GPU任务启用后，回退前先排空，保持任务来源节点和数据库结构兼容。

## 当前基线

v1.0.0承接已部署构建 `902af002f811`，包含小说/剧本导入、制作Skill、项目风格、资产与分镜、H3生成、剪映草稿、账号积分支付框架、软件权限及多GPU资源池。

已完成92项CPU/本地HTTP回归；真实节点为现有5090，第二台5090与Pro 6000保持停用预留。文本模型服务尚需配置。多节点协议模拟不代表真实双卡吞吐已验收；剪映草稿尚需在用户本机剪映版本确认。

[产品更新日志](CHANGELOG.md)

## 每次迭代的操作

1. 从现有版本新建 `v<版本>.md`，登记需求、修改、验收证据及限制；在 `release-notes.json` 顶部新增 `draft` 项，更新 `product-version.json`，不改旧记录。
2. 完成适用回归及隔离浏览器验收，填写 `added`、`fixed`、`validation`、`deployment` 和 `limitations`。只把确实完成的验证写入记录。
3. 封版时将两份清单状态改为 `released`，运行以下命令生成并校验文档，然后通过pre-commit，提交代码、文档和截图。为提交创建不可移动的 `lichtv/v<版本>` 标签。

```bash
python3 examples/deployment/zealman_gateway/studio_release.py render
python3 examples/deployment/zealman_gateway/studio_release.py check
```

1. 从已提交、无应用目录修改的源码生成两个前端包；`原始面板目录` 使用已保留的原始镜像静态文件，输出目录每次新建。不要把上次处理过的发布目录当作原始输入。

```bash
python3 examples/deployment/zealman_gateway/prepare_panel_branding.py 原始面板目录 /tmp/lichtv-root-版本
python3 examples/deployment/zealman_gateway/prepare_panel_subpath.py /tmp/lichtv-root-版本 /tmp/lichtv-ip-版本
python3 examples/deployment/zealman_gateway/package_panel_release.py \
  --root /tmp/lichtv-root-版本 --ip /tmp/lichtv-ip-版本 --output /tmp/lichtv-bundles-版本
```

1. 将三个包、当前 `deploy_account_gateway.py` 及 `configure_account_gateway.py` 上传至Web服务器的同一临时目录；保留现有私有 `lichtv-account-catalog.json`，首次部署才需要支付模板。按既有配置运行部署脚本：

```bash
python3 /tmp/deploy_account_gateway.py --bundle-dir /tmp \
  --https-config /etc/nginx/sites-available/liancheng-drama
```

部署器在变更前校验产品版本、构建哈希和Git提交一致，拒绝混包、开发稿或未提交源码；备份服务代码与SQLite快照，校验运行中API身份后才切换前端链接。`app/active-release.json` 保存实际激活目录、时间及备份位置。备份含私有数据，应仅由服务器管理员读取，不提交Git。

1. 发布后通过私有SSH隧道登录验收：`/studio-api/version`、网页更新记录和 `release.json` 应一致；核对用户、余额、订单、节点配置，确认原H3入口可用。使用SSH隧道提交登录凭据；公网测试只做匿名读取。

## 回退

先禁止新任务并排空已派发任务，记录当前发布目录；从 `active-release.json` 指向的备份恢复兼容的应用代码及前端链接，检查Nginx配置后重启服务。**不要用发布前的SQLite快照覆盖线上账本**。新增表可保留，涉及破坏性数据库迁移必须另写迁移与回退方案。旧版v1.0没有机器版本接口，回退到v1.0时以实际前端构建和服务健康为准，不能要求其提供v1.1接口。
