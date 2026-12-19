# 前端同源 API 说明

本文档描述当前前端公开合同。浏览器请求统一使用同源
/api/v1/_、/api/_ 和 /user-api/v1/\*，共享请求封装位于
frontend/src/routes/\_shared/api.ts。

## 当前研究入口

- Workspace、Document 和准备状态由 Workspace API 与 Document Preparation API 提供。
- Objective Discovery 使用 POST /api/v1/workspaces/{workspace_id}/objective-discovery。
- Objective 列表使用 GET /api/v1/workspaces/{workspace_id}/objectives。
- Objective 详情使用 GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}。
- Objective 范围预览使用 GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}/scope。
- 固定版本实验结果使用 GET /api/v1/workspaces/{workspace_id}/objectives/{objective_id}/experiment-analysis?analysis_version={n}。
- Work Item Task 使用 POST /api/v1/research-work-items/{work_item_id}/tasks，事件流使用 GET /api/v1/research-work-items/{work_item_id}/tasks/{task_id}/events。每次点击只处理一个阶段。新阶段发送 `expected_revision`。复核被拒的筛选稿时附上当前 `revalidate_task_id`，复用原任务和已保存的操作。明确重试时附上 `retry_task_id`，新建一次尝试。两者互斥。仅活动任务需要连接事件流。

Objective 页面负责读取 Objective、当前关联的 Research Work Item 投影和 PaperExperiment 投影。用户可在当前阶段明确启动、继续、恢复、校验已保存草稿或重试失败任务。Research 执行由 Work Item Task 负责，前端按事件流显示运行进度。页面不创建旧的 Objective Analysis 记录，不写 Finding，也不提供旧的 Evidence Map 或 review 页面。

## 工作空间页面

/workspaces/{workspace_id} 负责上传文档、显示准备进度和进入 Objective 列表。
文档准备仍按文档维度执行，页面通过 `document_preparations` 状态恢复。

/workspaces/{workspace_id}/objectives 展示候选和已发布 Objective 摘要。
/workspaces/{workspace_id}/objectives/{objective_id} 展示 Objective 详情和
工作项的本轮完成版本和 Objective 的已发布版本。两者相同时只请求一次。材料未查全时显示带出处的观察和限制，全部核查后证据不足时显示缺口、影响及补齐条件。上一版结论及其对比仍可打开。每一版的 JSON 和 CSV 都使用对应版本号导出。引用按当前工作区文稿和准备指纹核对，原件已变时保留当时的引文。

`/workspaces/{workspace_id}/graph` 是只读图谱。首次请求同源
`GET /api/v1/workspaces/{workspace_id}/graph`，只加载工作区根节点。
选择节点时读取 `GET …/graph/nodes/{node_id}`。在本次图谱访问中，工作区和论文
详情可在 15 秒内复用，最多保留 32 条；结论和原文等详情在重新选中时重读。
从同一工作区的子页面返回时，重新读取根和最多 12 步已成功的展开，沿用新响应的
游标。只在内存中保留阅读位置，刷新图谱或切换身份、工作区时清除。
按方向和关系展开时读取
`GET …/graph/nodes/{node_id}/neighbors`。节点类型只筛选已加载画布，
分页游标按工作区、节点、方向和关系隔离。证据链只展示当前发布结论的
`evidence_edge_ids` 中已加载的边。原文链接携带 `source_ref` 和
`source_version`，不可定位的引用保留摘录和原因，不生成跳转链接。

/workspaces/{workspace_id}/assistant 是 Conversation Agent 入口。它拥有
会话、消息、Operation 和审批轨迹，Research 真值由 Research 模块维护。

## Dataset 导出

`/dataset` 是全局训练数据工作台。已应用的完成时间、任务类型、状态和排序保存在 URL 中。
表格按完成时间排序并分页，详情抽屉支持在当前页切换候选记录。
导出按钮需要 `training_data.export`。面板沿用当前列表筛选，也可独立调整。
勾选本页记录后，预览和创建都限制在所选记录内。
预览显示可导出数量、数据分片和预计大小，确认时按同一组条件生成快照。
关闭面板后可在当前页面重新打开并查看进度。完成后可查看导出数量、SHA-256 和下载期限，
并通过下载按钮保存 ZIP。请求由 `_shared/trainingData.ts` 发往同源 SFT API。

## 共享请求约束

- 所有请求通过 \_shared/api.ts 使用 same-origin cookie。
- JSON 响应使用 {code,message,data,meta}。
- 请求函数验证响应中的 workspace、Objective 和 analysis version 身份。
- SSE 开始前处理 JSON 拒绝，开始后处理错误事件和取消。
- 下载请求先识别 JSON 业务错误，再保存文件。

历史 Objective Analysis、Evidence、Finding review、Evidence Map 和数据集
接口已经从前端请求层与页面移除。历史 Alembic 文件只用于数据库升级链，
不构成浏览器合同。
