# PR 09 · AI 挖空候选

## 使用与隐私

服务端读取环境变量，浏览器不接触密钥。未设置密钥且未指定本机模型时，规则抽取仍可用。默认服务为 https://api.deepseek.com，默认模型为 deepseek-chat。设置 ZHIJING_LLM_BASE_URL、ZHIJING_LLM_MODEL、ZHIJING_LLM_API_KEY 和 ZHIJING_LLM_TIMEOUT（秒，默认 60）。仅本机回环可用 HTTP 或不设密钥。地址应为兼容 API 根路径，不含认证信息、查询串和片段。不会跟随重定向。

进入审核工作台，在所选片段上点“AI 生成”。首次确认按当前浏览器内的账号和接收方记录，取消则不调用。浏览器只向知径发送已确认的主机和端口。服务端向该模型发送系统指令与选中段落的全文，不附带项目中其他资料。只有明确可以外发的资料才应使用云端模型。更换接收方时必须再次确认。关闭页面不能保证已开始的外部调用被撤销。

## 接口

- GET /api/workspace/llm/status 返回 configured、host、model、reason。配置可用只代表通过本机检查，不代表额度、服务或模型可用。
- POST /api/workspace/projects/{pid}/passages/{sid}/generate 接受 {"confirmedHost":"api.deepseek.com"}。成功返回 created（含审计的审核题目）、skipped（重复数）、rejected（answer 和 reason）、gapReason 和 model。
- 未登录 401，项目或片段不可访问 404，旧版或超过 6000 字 400，模型未配置 503，接收方不匹配 409，同一账号已有任务 429。以上场景均不得外发。上游故障或格式错误 502。外发后片段被替换、删除或冲突状态变化返回 409，不写入候选。前端刷新配置并比较 host，接收方未变化时不自动重发。
- 接收 chat/completions 的 choices[0].message.content，内容须为含 candidates 数组的 JSON 对象。每项必须含字符串 answer、contextBefore、keypointTitle、reason。取前 50 项，最多写入 10 题。原文重复时通过紧邻前缀定位，重叠出现也计数。审核记录为 extract_llm，正常候选 pending_review，冲突候选 suspended，未经人工审核不得练习。

## 验证范围

单进程按账号互斥，模型请求期间释放数据库连接。状态复核比较请求前后快照，无法感知期间变化又恢复的字段。逐字证据只约束挖空答案和题面，模型给出的考点标题和理由仍需审核。测试使用合成文本、本机假 HTTP 服务和浏览器拦截，不验证付费服务、真实内容质量或多进程互斥。
