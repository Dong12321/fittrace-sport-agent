# 循练 V2：分类学习资料与本地 RAG

2026-12-18 快照含 30 篇，健身 12 篇、羽毛球 11 篇、篮球 7 篇，共 92 个片段。28 篇为 source_checked，2 篇为 editorial_template。已核对来源不代表个体指导经过专业审核。正文见 [源资料](../data/exploration_cards.json)。

## 内容与来源

- 健身：热量缺口、卧推、坐姿推胸机、工作组和训练量、渐进调整、训练反馈。参考 [NIDDK饮食与活动](https://www.niddk.nih.gov/health-information/weight-management/adult-overweight-obesity/eating-physical-activity)、[ACE动作库](https://www.acefitness.org/resources/everyone/exercise-library/)、[坐姿推胸图解](https://www.acefitness.org/resources/everyone/exercise-library/188/seated-chest-press/)、[ACSM2026综述](https://pmc.ncbi.nlm.nih.gov/articles/PMC12965823/)。
- 羽毛球：握拍、后场移动、头顶击球发力、球拍、球线和磅数、训练比赛反馈。参考 [Special Olympics握拍图文](https://read.nxtbook.com/special_olympics/guide_books/badminton_coaching_guide_2026/coaching_badminton.html)、[Badminton Europe教练教育](https://development.badmintoneurope.com/cms/?cmsid=341&pageid=5514)、[YONEX球线分类](https://www.yonex.com/badminton/strings)、[2026产品目录](https://www.yonex.com/media/wysiwyg/Catalog/Yonex_Badminton_2026.pdf)。
- 篮球：原地控球、投篮动作与命中率记录。参考 [USA Basketball控球背景](https://www.usab.com/news/2014/01/off-the-dribble)、[基础投篮示范](https://www.usab.com/play/player-resources/skills-drills-players-foundational-shooting)。

来源可定位不代表完成专业审核。BWF视频目录本次抓取返回402；ACSM直接页面出现浏览器验证；YONEX产品PDF过大未完整读取；USA Basketball静态抓取只返回页面标题。文档/媒体保留对应访问说明，不声称全部示范已完整观看。Special Olympics/学校教学背景也不作为成年用户的个体训练处方。

图片、视频当前使用外部链接卡片，可以打开来源中的图文和示范；没有下载或重新托管，不保证在中国大陆网络可播放，没有实现自动视频理解。哑铃推胸图文明确标注为哑铃版本，不冒充杠铃卧推示范。每篇包含目的/条件、步骤或记录方法、常见问题与边界。分类如 `健身 → 动作技术 → 卧推`。

## 切块、召回与重排

指南按二级标题切块；过长章节再在完整句末分段，保留父文档ID、专项、分类、来源与媒体。短独立单元不机械添加overlap。完整练习卡仍可作为原子块保存条件和动作。

先按 fitness/badminton/basketball 隔离索引。BM25使用中文字双元组与英文数字词；LSA使用字符2–4元TF-IDF、SVD和余弦相似度。这是本地小语料潜在语义基线，不是BGE等预训练embedding。

两路各最多30候选，RRF(k=60)融合。重排权重：归一化RRF45%、BM2530%、非负LSA相似度15%、标题重合10%。权重尚未由真实用户题集调优，不是Cross-Encoder，分数不是正确概率。当前要求词面重合才返回证据，可能漏掉同义改写；最多返回5条，整篇由父文档ID读取。

## Python接口与编辑

`from rag import retrieve, knowledge_summary, knowledge_document, save_document`

- `retrieve(query, sport, top_k=5)`：证据包含parent_id/category/source_url/media。
- `knowledge_document(id)`：接受父ID或片段ID，返回完整资料独立副本；不存在返回None。
- `knowledge_summary()`：返回文档元数据与片段。
- `save_document(data)`：仅由已鉴权的管理员业务接口调用，该函数不是鉴权接口。校验合法ID、专项、标题、正文、来源、分类及HTTP/HTTPS链接。媒体为 `{type:"article"|"image"|"video",title,url,access_note?}`，拒绝javascript/data等协议。支持新增与更新，同目录临时文件完整写入再原子替换，串行写入并清理语料/索引缓存；编辑不能把资料自行标为“已专业核实”。

当前单服务进程的管理编辑立即生效；手动改JSON后重启。多进程部署需要跨进程版本同步，不能只依靠进程内cache_clear。

## 验证与限制

在仓库根目录执行 `.\.venv\Scripts\python.exe -m pytest evals/tests/rag -q`。使用 `.\验收.cmd evals` 同时运行 [30 道检索题](../../evals/cases/rag_eval.json) 和工作流检查。输出在 `evals/runs/` 的本次目录。

测试覆盖专项隔离、切块、无证据情况、编辑和保存、缓存刷新以及指标计算。检索题是项目内合成样例。历史结果见 [检索报告](../../evals/reports/knowledge-review-20261204-rag.json)，指标不能推导出真实用户体验或训练效果。
