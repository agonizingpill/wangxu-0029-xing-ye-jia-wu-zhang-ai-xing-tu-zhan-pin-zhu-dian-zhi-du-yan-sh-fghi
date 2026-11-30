# 星页架 · 无障碍星图展品珠点指读验收

东码头天文馆由一名保管员和四名无障碍展陈技师维护触摸星图。技师原用 `猎户触读牌点位表.csv` 记录凸珠顺序，另收蒙眼试读手记及实物盘号。版更后旧点位会混进验收，单路缺段容易当作通过，同一次读者的重复轨迹会被误当成两份证据。星页架管理实物盘、标星珠点、版内参考路线、独立试读和可追溯声明。试读信号为合成演示参数，声明用于馆内展品交接。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://localhost:18608/health
```

网关 18608、FastAPI 19608、PostgreSQL 18108，OpenAPI 在 `/openapi.json`。五容器为 Nginx、FastAPI、模型 worker、PostgreSQL、Redis 心跳。域模型与路由在 `backend/domain/`，约束在 `backend/migrations/`。本机可安装后端 requirements，配置 `PROJECT_ID`、`DATABASE_URL`、`REDIS_URL` 与 `JWT_SECRET`，运行 `uvicorn main:app`、`python -m core.queue_worker`。演示种子安装 `ORION-DEMO` 第 1 版与 30 条历史合格摘要。保管员、技师、观察员登录后使用 JWT Bearer。MIT License。

| 账号和密码 | 业务任务 |
|---|---|
| `admin / admin-wangxu-demo` | 登记展品与实物版本，核准校准摘要，签发盘级声明 |
| `operator / operator-wangxu-demo` | 建珠点及有序路线卡，见证蒙眼触读并提交采样 |
| `viewer / viewer-wangxu-demo` | 核对参考卡、降维证据与各路线的两份验收轨迹 |

## 示例剧本

1. 09:00 查看 `ORION-DEMO` 与 `PLATE-ORION-01`，核对台账版本。
2. 09:20 录入 `BEAD-M1` 至 `BEAD-M4` 的珠径，按路线给出起始边和转向。
3. 09:45 用甲、乙两名独立读者的留样记录停留、偏移和摸索次数，查看降维诊断。
4. 10:30 修正凸珠后新增第二版。旧盘采样仍可追溯，无法插入当前验收。
5. 11:15 在第二版腰带卡和肩点卡上重新试读，截断轨迹保留记录但没有放行资格。
6. 13:00 主管尝试冻结声明，肩点卡只有一份合格读者证据，得到拒绝。
7. 14:10 补齐另一位读者的完整路线，确认同一读者不能为同一张卡贡献两份证据。
8. 15:00 主管冻结声明并交给展台，查验员核对版内每张卡的两个轨迹编号。

## 指标及状态

模型特征为单条轨迹的停留时长中位数、横向偏移的九十分位数、平均摸索重试数、停留时长极差。参考摘要经 RobustScaler 与两维 PCA 投影，记录重建误差、按解释方差标准化的投影距离及解释率。训练诊断的 95 分位乘 1.25 形成审查界线，低于 0.35 的诊断界线使用 0.35。参考样本不足或独立变动维度不足拒绝打分，训练摘要 SHA-256 随证据保存。

完整路线要求实际珠点序列和卡片一致。合格资格还要求见证蒙眼和两项数值诊断达标。一张路线卡每位读者每版本最多贡献一次。声明需每张卡至少两位合格读者，签署后锁定版内资料。状态由当前版、完整路线、合格位和声明表推导，分别见 `exhibits.py`、`evaluations.py`、`declarations.py` 与迁移约束。
