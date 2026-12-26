<#
FLAnalyzer · blade-quant 一键安装 / 一键刷新（Windows PowerShell）

作用：
  1. 检查 Python / pip，缺失就明确告诉你装什么
  2. 在目标目录建 venv 并装齐依赖
  3. 下载已通过审计的 app_v84_hermes.py 与 configure_blade_quant.ps1（固定 commit）
  4. 写入启动脚本（会自动加载 config.env），并跑一次 --diagnose 自检
  5. 打印配置 Telegram / DeepSeek 的那一条命令

已经装过的目录会自动走「刷新已有安装」快路径：复用 .venv、依赖已满足就不装包、
只更新程序和启动脚本，config.env 一个字节都不碰。

用法（复制整行到 PowerShell，回车即可）：
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/jiafang81yifang/FLAnalyzer/master/install_blade_quant.ps1 | iex"

注意：这条 URL 里的分支必须是默认分支（master），不能是任何 cursor/* 分支。
复制提示的人拿到的必须是主线上这个安装器；若指向某个功能分支，用户会被静默装回
该分支上的旧 $PinCommit 与旧程序。full_audit 的 hint:default-branch 会盯着这一点。

可传参数指定安装目录（默认 C:\DevProjects\blade-quant，没有 C:\DevProjects 则用 用户目录\blade-quant）：
  & { $env:BLADE_INSTALL_DIR='D:\blade-quant'; irm <上面的URL> | iex }
#>

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# 老版本 Windows PowerShell 默认不启用 TLS 1.2，会导致下载和 pip 失败。
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls11
} catch { }

# 程序和向导都固定到同一个 commit（$PinCommit），受分支后续变动影响为零。
# 注意：这个 commit 必须同时包含 app_v84_hermes.py 和 configure_blade_quant.ps1。
# 改这个值必须同时更新两份文件都来自同一个 commit，否则刷新会装到不一致的组合。
# 33e1a64 = 31池统一100%基准(jc%去水) + TG读ds_payload内包 + 市热超理论/heat按序输出
# 0725f23 = 冻结λ落到记录(31表theory不再整列空) + 市均页405时竞彩31仍抓/自愈补齐那9项
# daa0ad1 = 发报质量门真的会拦(缺六盘口/缺DeepSeek外壳拒发) + 空HTML不再顶掉整份正文
# 8d779bb = 删除与并集逻辑矛盾的旧路径(500页解析/旧引擎发报链) + 六盘口诊断每场每阶段一行
# 9edddaa = 竞彩31/市场26·25 比分口径模块上线(同口径桶比较进报告) + 10万组e2e压测与冻结时钟
# da5f14c = 澳客双路由按序回退(直连优先)+NO_PROXY 不再被当日志出口+cookie预热真的发生
#           +六盘口整侧未抓不再报0条+测试不再依赖开球时间
# a777bd5 = 四套比分矩阵五段改造(市均×竞彩对比/市短/市热/冷门窗口)+市均前16进球矩阵
#           +TG正文全中文(原因码/来源标识集中映射,模型英文回包重试)
#           +0球~7+ 均赔/比分表固定两页(0~3球/4~7+)且页间页尾各自成条
# 2844f0c = 视角7顺位追踪矩阵接回报告(独立成条) + API-Football作市场数据补充源
#           (向导里配 API_FOOTBALL_KEY，--check-api-football 可自检连通)
# a1231a9 = 31表表头分组+来源缩写澳比/竞比+全等宽+Δ列名自解释
#           +0球~7+表按市均前15网格重排+报告数值统一定点2位
#           +测试串扰根修(全量读数恢复可信，不再有随机红)
# 15199e1 = 市热全列核对空桩补实现 + TG HTML 分块平衡 + 0球表59项/均赔全空修复
#           +CLI 加载 config.env + 安装器 GBK 乱码 + API-Football 主源与三级ID映射
# 08962bb = TG报告所有矩阵统一等宽网格(市短/市热/三套/两源) + 统一自动分页(超长才分/每页重挂表头/页码)
# 690038e = r7：500 网兜底补缺(澳客抓不到时真抓亚盘/大小球/欧指/让球+竞彩31项) + 竞彩31项落出处表
#           (补进来的比分进「竞彩」列并标「竞比」，不再顶成市均)
# 5f0fc89 = r8：报告删段收敛(下线战术池/视角7/六盘口事实板/六步收敛/两源矩阵) + 市短改赔率差口径
#           +各矩阵与31表补队名抬头 + 研判给出两个比分
# 6ada322 = r9：
#   * 统一收敛仲裁成为「主推赛果/首选比分/次选比分」唯一出处；
#     正文解析不再回写决策字段，predicted_result 由判定块写，方向锁（含操作员 /方向）
#     只作入参约束；
#   * 实机日志 A1~A4 硬错误修复（合并表列宽按显示宽度、矩阵抬头队名三级兜底、
#     赔率/日期不再被当成比分、阶段1 bundle 不再每场被重建）；
#   * 复盘与本场机器学习给出实际比分的市短/市热归因（七种 verdict，缺赔写「无法归因」）。
# 2101e2b = r9 定稿：合并表第一列改白名单，英文元数据键不再被当成比分印进正文
#           （103 轮验收 R3 第 68/72 轮抓到）
# 24efa11 = r10：澳客移动端接口嗅探器（Playwright 惰性导入，按需 --sniff-okooo）
#           + 抓取值与合成值严格分流（合成分参与则拒绝出结论）
#           （当时的 --parse-okooo-json 已随研判引擎移除，仅存历史记录）
#           + 内嵌模块 22→24 + 安装提示不再指向不存在的文件
# 8eea4d8 = r11：API-Football 补源真正发得出去（队名表 145→499、竞彩截断队名
#           单向解析、撞车不自动补、窗口候选点名）+ 覆盖安装时对照表会升级而不是
#           沿用旧表 + 提示词不再把 5 球档当成唯一被列举的候选 + 队名可得性单一真相
# f008df5 = r12：亚盘符号统一「主让为负」（「受X」为正，7 场主客对调修好）
#           + 大小球四分盘按半注结算（3.25 盘下限 3.672→3.4175，不再当 3.5 盘）
#           + 统一基座大小球/亚盘走盘与半注口径 + 每场申报 API-Football 连通性
#           + 市均前16 表尾逐项披露被截比分、页码单独成行、横幅只按真实缺口
#           + 矩阵抬头队名单一来源（数字 Match ID 不再顶替队名）+ 仲裁方向词表
# b58abe3 = r13：判定块给出两个比分赛果 + 主推方向 + 大小球（缺项点名不印「-」）
#           + 零和比分信号接入 ML（zero_sum_score，第 25 个内嵌模块）
#           + 判定块补市均输入（首选不再 43 场恒 0-0）+ 市均前16 分母只认市场出处
#           + 日志如实化十条 + 联赛名从澳客 title 回填 + 平局链按竞彩31项过滤
# 7a64f98 = r14：出报断链修好（31表/敞口/大球赔率三处读错落盘形状）
#           + 缺口块读真实抓取结果（13格/10格两项假披露，新增 source_not_collected）
#           + 特征落盘补主键（analyze_match 缺 fixture_id，特征此前从未写入）
#           + 判定块三处统一（对照行/TG判定/落盘复用同一份引擎结果，不再恒 0-0）
# 361cf02 = r15：数学/逻辑缺陷九条（中文盘口整场丢失、大小球误用亚盘符号、球均赔分母、
#           判据读整后的差、方向字面量错配、市热判据取错集合、第二刀安全阀静默回池、
#           闸门 no_eligible 静默放行、分桶各写一份）+ 方向锁三条（进仲裁方向投票、
#           清单不再裁剪同向比分、读锁失败如实披露）+ 31项波胆市热市短识别
#           + 三项计数共振 + 千次长跑回归脚本 + 九个报告段下线
# 3281319 = r16：汇总报告三格结论同源（胜平负与大小球都由首选比分推出，构造上
#           不再打架）+ 概率面与方向锁降级为带源参考行 + 盘口线只解析一次（印刷
#           与推导共用同一值）+ 汇总卡补上 direction_lock / wdl_pct 的真实生产者
# d8b5cb1 = r17：预判同质化收口。根因在引擎第五步：0-0 独吃 +40(市短方向)
#           +45(防守重点) +35(三盘通杀)，而 +35 只给 0 球格、defense_focus 被
#           is_draw_inverted 强制成 'draw'，两道叠加把五场压成同一个首选
#           + 新选号规则：市短/市热各自胜平负三向只数 → 头向 → 只数差做比分归因
#           → 定方向 + 优先池，取代市均赔率最低
#           + 学习研判并入 ML：双口径永久分栏（全列与比分归因并列，分母不同不得
#           互相替代）、缺源五原因码、首选/次选逐场分写、四块诊断（主因≤3条 /
#           逐场成因解析 / ML 对照 / 下周建议）
# da59ebb = r19：四条并行改动合并
#           + 市热/市短唯一判据改为去水隐含概率差（两侧各自把 1/odds 归一到 100
#           再相减；返奖率折价被约掉），第二刀按新口径重标定，cs31 映射随之交换
#           + 赛前方向改由只数归因决定：先由市热/市短三向只数定出方向，再按该
#           方向收窄候选池；方向锁降级为仅操作员来源可覆盖，收窄后池被清空时
#           如实收成「未形成」，不再拿引擎硬编码的 0-0 冒充方向内结论
#           + λ 补偿顺序修正：offset 只作用于融合前的市场隐含 λ，不再在融合后
#           叠加一次（旧实现会把历史先验精确抵消），报告按真实权重回报 alpha
#           + 退役从未生效的 ML 融合分支：ML 只出参考读数，不参与概率矩阵
# b32bcf4 = r21（r20 未单独钉）：删除五阶绞杀引擎，比分只由统一收敛仲裁给出
#           + score_direction_v3 独立模块（方向唯一出处）+ 报告逐场拆解 + 门禁自检
#           + 31 项归因规则层接回统一收敛仲裁，只在仲裁候选内定序
# 9c2ddd4 = r22 hotfix：模块级 _score_wdl 挂到 DeepSeekAnalyzer 类面
#           （staticmethod，不复制判据）；修实盘每场「分析受阻」——
#           analyze_match 比分落盘处 AttributeError，方向锁 DTI 后校验从未执行
# 81622be = PR #143 的合并提交：修澳客比分三条缺陷
#           + A（数据造假级）市均缺失时竞彩赔率不得填进「市均」列——
#             市均两列与来源列写 —，覆盖数按真实市均算；
#             市短/市热写「不可判定（缺市均）」，不再输出「同价 31 项」
#           + B 405（path 级拦截）补真实替代路径：两条直连候选 + 代读写出口
#             （返回体必须含 table#datatable 才算成功），失败逐条列出试过什么
#           + C ready=False 时最终判定整块「未形成」，不出首选/次选/方向/大小球
# 0b16057 = PR #145 的合并提交：2026-12-13 核心风控接入仲裁
#           + 去噪：赔率 ≥50 或总进球 ≥7 剔除，15～25 留作有效爆点
#           + 0球均赔全场最低且 0-0 未抬赔则闷平（方向平、首选 0-0、次选 1-1）
#           + 0-0 与 1-1 均被抬赔则阻止虚假平局反超
#           + 主胜概率 50%～60% 且市短多于市热、市短头向平或负则次选拆平局
#           + 概率面单一方向明显占优时，静态比分仲裁不得逆向覆盖主方向
# 5eee53e = PR #147 的合并提交：系统识别器接入终裁
#           + 每场方向、首选、次选走 recognize()
#           + 概率面可以覆盖方向锁，并记录冲突；连续四式只作归因对照
#           + 缺字段隔离，不补零；缺市均仍写 —
# dd2e944 = PR #150 的合并提交：赛果学习报告 + 缺降幅不再整批未形成
#           + 含 PR #149（44d5d33）：价差口径、三分母、不在三十一项、
#             同一次识别、没有机器学习首选不写训练成功
#           + 只有算不出概率面份额才写未形成；缺降幅不单独阻断，不新造降幅
# 4c32313 = PR #152 的合并提交：分析分区不再引用未定义的 info
# 9e177b6 = PR #154 的合并提交：市热/市短归属对齐同一次识别
#           + 本场归属只留识别给出的一个标签，静态目录并列并标层名
#           + 选比分前核对概率面、让球、去噪压差；冷门风险时次选离开该极端方向
# c3295e1 = PR #156 的合并提交：市热/市短收成一份去水名单
#           + 分组走去水概率差，中性不进名单；原始赔率差只作核对列
#           + 每日复盘按阵营统计，剔除原因用中文
# d0db6bc = PR #158 的合并提交：补回研判里的顺水推舟
#           + 全量断言改成跟去水分类对，不把中性和剔除写回名单
# 1ddc63e = PR #160 的合并提交：停用反超判定，并写入市热胜平负均差
#           + 核心判别与逐场拆解不再用平局受保护得分压过胜负
#           + 市热矩阵胜、平、负均差用未舍入去水概率差，报表两位小数，缺值写 —
#           + 归因头向并列不再按书写次序取胜
# cb6f75d = PR #162 的合并提交：每场报告标明是否用了 API-Football
#           + 用了写「本场已用 API-Football」
#           + 没用写「本场未用 API-Football，分析无效」，不出首选、次选、方向和大小球
# bb31ad7 = PR #164 的合并提交：已连通且能对上的场次必须用上该场数据
#           + 健康检查的「今日 0/7500」不再把能对上的场次判成无效
#           + 赛号前缀和 fixture_date 也能对上，取到赔率才写「本场已用 API-Football」
#           + 没取到该场数据才写「本场未用 API-Football，分析无效」
# 7ce165e = PR #169 的合并提交：冷门票改本场分位 + 候选排序改用去水概率差 ΔP
#           + `_is_cold_hedge` / 信号分类不再用绝对赔率 8.5，改本场分位
#           + 识别器排序键由 (-spread, jc_odds) 改为 ΔP（未舍入）+ 去水份额
#           + ΔP 仍只在本场分类器池内归一化（总进球≥7 / 任一侧≥50 不进池）
#           + 单文件已随该功能重建（内嵌块与功能同源）
# 4338fb8 = PR #170 的合并提交：仲裁层交出同向候选序
#           + scores 是终裁首选、次选，再加识别器按 ΔP 排好的同向竞彩报价
#           + 缺字段时候选序留空，不拿更早一次仲裁的次选来补
#           + 冷门票分位、ΔP 排序、0.70/0.50、早退、反超停用、API-Football 报告都保持
# 8c43d9d = PR #171 的合并提交：对阵短名按两队一起对上 API-Football
#           + 标题里的 VS / 对阵也能拆出主客
#           + 墨尔本这类撞车短名，靠另一队和窗口里唯一那场收窄
#           + 不来梅、米堡这类写法对上表里的队；表里没有的队仍标无效
# f538587 = PR #173 的合并提交：让 2 球和让 3 球场次进入在售名单
#           + 胜平负未开售、让球胜平负在售的场次仍建场
#           + 让球整数从让球盘读入，±2 与 ±3 与 ±1 同一条路径
#           + 桌面 data-rq 认 -2.0 和「让2球」「让3球」（主让为负）
#           针指这次合并，不指功能提交 4b141e5，也不指改针提交
# 51991fe = PR #175 的合并提交：未映射队名按时间窗和唯一锁定自动学习
#           + 主表和别名都未命中才学；±15 分钟，联赛已映射且窗内有该联赛时只留同联赛
#           + 唯一或双侧交叉印证，且累计命中 >= 2，或单次高置信无冲突，才写入 source=auto
#           + 多候选、窗外、冲突不写正式库，不贴赔率，不出首选、次选、方向、大小球
#           + 去水、识别器早退、0.70/0.50、反超、冷门票分位、ΔP 排序未改
#           针指这次合并，不指功能提交 aa0aaab，也不指改针提交
# ad66756 = PR #177 的合并提交：未开售从队名剥掉，开球时间差用真实钟点
#           + 「未开售」和赛号抬头里的销售状态不进入队名，也不写入对照表
#           + timestamp 为 0、毫秒或与 date 钟点不一致时改用 date，时间差不再集体是 0.0
#           + 窗口内唯一锁定且一侧已映射就用这场；占位联赛「竞彩赛事」不写 fixture 映射
#           + 多候选不写正式库、不返回 fixture；正式映射有冲突则不写，本场仍使用
#           + oddsData 的 SportteryNWDL 进入六盘口胜平负；亚盘/大小球 405 仍披露、不编造
#           + 去水、识别器早退、0.70/0.50、反超、冷门票分位、ΔP 排序未改
#           针指这次合并，不指功能提交 427f8d0，也不指改针提交
# 3b6014b = PR #178 的合并提交：反方向不再按竞彩隐含概率最高锁定首选
#           + 识别器排序去掉竞彩隐含概率；缺市均不退到竞彩份额
#           + 反推矩阵不标降级，不写入判别正文
#           + 逐场拆解不印反推矩阵结论，已定方向内按未舍入去水概率差落比分
#           + 去水阈值、识别器早退、0.70/0.50、反超、冷门票分位、未舍入 ΔP 排序未改
#           针指这次合并，不指功能提交 b64aff8，也不指改针提交
# e8f7f5c = PR #179 的合并提交：已取到的波胆写入 31 项市均列
#           + 缺的比分格不进表，不补 0，不用别的公司赔率凑满
#           + 胜平负、总进球与竞彩同盘对照并出研判；研判用未舍入隐含概率差
#           + 总进球 7+ 与赔率不低于 50 的项只展示，不进这次对照的归一
#           + 未用场次仍标分析无效，不出首选、次选、方向、大小球
#           + 去水阈值、识别器早退、0.70/0.50、反超、冷门票分位、未舍入 ΔP 排序未改
#           针指这次合并，不指功能提交 5023997，也不指改针提交
# 8c2cefd = PR #181 的合并提交：删掉由首选比分反推的研判规则
#           + 主推方向只读识别器已经写下的方向，不再由首选比分改写
#           + 大小球不由首选比分的总进球对盘口推出
#           + 反推矩阵不进入判别正文、逐场拆解和研判结论
#           + 没有归因头时不按第一候选比分读方向
#           + 去水阈值、识别器早退、0.70/0.50、反超、冷门票分位、未舍入 ΔP 排序未改
#           + API-Football 波胆写入 31 项市均、缺格留空、未用场次分析无效，都未改
#           针指这次合并，不指功能提交 d95cc17，也不指改针提交
# 9f393ef = PR #182 的合并提交：补竞彩队名写法，并把赛程联赛接到匹配
#           + 繁体队名折成简体后再对表
#           + 占位符「竞彩赛事」不再挡住本场真联赛名
#           + 本轮赛程队名和开球时间优先于历史记录
#           + 对不上的场次仍标分析无效，不出首选、次选、方向、大小球
#           + 去水阈值、识别器早退、0.70/0.50、反超、冷门票分位、未舍入 ΔP 排序未改
#           + API-Football 波胆写入 31 项市均、缺格留空、未用场次分析无效，都未改
#           针指这次合并，不指功能提交 6aaa676，也不指改针提交
# 98c7a4d = PR #184 的合并提交：大小球盘口进入研判，并落地去水张力闸门
#           + 已取到的盘口线印进判定和汇总；缺双边水位只保留盘口线
#           + 公司页 405 继续披露，不编盘口
#           + 澳客空槽时，本场已取到的 API-Football 大小球、亚盘、胜平负补进分析
#           + 大小球先去水，再比同线水差 0.15、盘线位移、比分池和冲突熔断
#           + 大小球仍不由首选比分反推
#           + 未用 API-Football 的场次仍标分析无效，不出首选、次选、方向、大小球
#           + 去水阈值、识别器早退、0.70/0.50、反超、冷门票分位、未舍入 ΔP 排序未改
#           针指这次合并，不指功能提交 73b0016，也不指改针提交
# 4763364 = PR #186 的合并提交：澳客缺亚盘、大小球时从 500 和 API-Football 补进研判
#           + 500 析页真值写入空槽，盘面让球标签可补亚盘
#           + API-Football 按 Home/Away 解析亚盘，首选公司缺盘时扫其余公司
#           + 六盘口命中与公司页 405 仍按原样披露，缺项不编造
#           + 大小球仍不由首选比分反推；去水、识别器、0.70/0.50、反超未改
#           针指这次合并，不指功能提交 ee43dcb，也不指改针提交
# 8d47211 = PR #188 的合并提交：先归一化，再过陷阱门控，最后按状态路由出比分
#           + 固定权重和单一泊松不再直接定首选
#           + 拒判观望或高波动需校准：不出可执行首选、次选
#           + 缺字段显式标记，禁止均值或零冒充实测
#           + 市短市热、大小球去水、API-Football 必用、0.70/0.50 接到这三段流程
#           针指这次合并，不指功能提交 a7025d9，也不指改针提交
# 3a6f60c = PR #190 的合并提交：报告缺值与门控盘口按正文收口
#           + 逐场拆解缺项改印中文
#           + 陷阱门控缺侧、头向占比、合并表缺市均写 —
#           + 六盘口已有的让球和大小球进入门控，缺了才记缺口
#           针指这次合并，不指功能提交 d68df27，也不指改针提交
# 71ea32d = PR #192 的合并提交：胜平负、亚盘、大小球只读接口数据
#           + 大小球读接口总进球，不读大小球盘口线
#           + 缺对应接口数据时披露缺口，不改用澳客、500 或本地旧判定
#           针指这次合并，不指功能提交 04ddbe7，也不指改针提交
# 1be8be7 = PR #194 的合并提交：大小球改读接口盘口、大、小
#           + 总进球不顶替大小球；缺这场大小球写「接口大小球未取到」
#           + 汇总概率面、门控比分和竞彩赛号按本场已有数据写出
#           针指这次合并，不指功能提交 188d281，也不指改针提交
# 52a0420 = PR #196 的合并提交：盘口桶、镜像波胆、防冷补位和异常降权
#           + 缺亚盘写「接口亚盘未取到」，不用胜平负赔率差代理分桶
#           + 2.50 大球和 3.50 小球只读接口对应大小球盘口
#           针指这次合并，不指功能提交 18e9031，也不指改针提交
# 3a6a0d8 = PR #198 的合并提交：亚盘只读接口盘口、主、客
#           + 三项不齐写「接口亚盘未取到」，不用胜平负、竞彩让球、澳客、500 或本地规则补值
#           + 报告印盘口、主、客，数值两位；盘口符号保持接口原文
#           针指这次合并，不指功能提交 528d5f0，也不指改针提交
# 1443c64 = PR #200 的合并提交：槽位标签、优先级仲裁和异常降权
#           + 缺亚盘写「接口亚盘未取到」，不用胜平负反推分桶
#           + penalty 达到 0.50 禁止主推；陷阱门控仍单独裁决执行资格
#           针指这次合并，不指功能提交 7b0e723，也不指改针提交
# 98150dc = PR #202 的合并提交：API-Football 覆盖校验、配额快照和槽位落盘
#           + 不支持的盘口标 source_not_collected，不空耗配额重试
#           + 缺亚盘写「接口亚盘未取到」，不走 proxy_bucket
#           针指这次合并，不指功能提交 a4fda05，也不指改针提交
# 66a309a = PR #204 的合并提交：停止手机盈亏与亚指/大小球抓取
#           + 删除亚盘、大小球「只认手机通道」准入
#           + 亚盘、大小球研判仍只读 API-Football
#           针指这次合并，不指功能提交 80999e9，也不指改针提交
# 2d58198 = PR #206 的合并提交：汇总明确给出亚盘和大小球赛果
#           + 亚盘按接口主、客报价写主赢盘或客赢盘
#           + 大小球按接口大、小报价写大球或小球，不再停在偏大
#           针指这次合并，不指功能提交 d74ae3c，也不指改针提交
# 8dc2c90 = PR #208 的合并提交：缺大小球或亚盘时不再刷清算v2未形成
#           + 抓取阶段不再提前清算；接口盘口写入之后三项不齐保持沉默
#           + 大小球、亚盘仍只读 API-Football，缺了写既有缺口
#           针指这次合并，不指功能提交 b288610，也不指改针提交
# 3e9bf48 = PR #210 的合并提交：研判、复盘和学习报告只按已取到的接口数据写赛果和缺口
#           + 核心判别和逐场拆解不再进 TG；大小球只读接口盘口、大、小
#           + 战役复盘和每日学习不再发旧命中台账，缺接口的场次写分析无效
#           针指这次合并，不指功能提交 4d3ae48，也不指改针提交
# f4a0c03 = PR #212 的合并提交：删除规则库读写展示链路，并清除相关称呼
#           + 熔炉、复盘、学习报告不再写回规则条文
#           + 业务判据保持原样，不改胜平负、亚盘、大小球
#           针指这次合并，不指功能提交 19e8fa1，也不指改针提交
# db6e104 = PR #214 的合并提交：大小球盘口锚点改成「2.5大球  赔率」「3.5小球  赔率」
#           + 缺值仍写原来的缺口句，不编赔率
#           + 大小球判定保持原样
#           针指这次合并，不指功能提交 e5e0d3c，也不指改针提交
# 8c37a27 = PR #216 的合并提交：首选次选改为先过滤再四层加权
#           + 跨线回捞只读本场更早的 API-Football 波胆快照
#           + 只有一档快照或更早没有该比分报价时不回捞，报告写「早盘市均未取到」
#           + 7 球和 7+ 不并进 6 球档
#           针指这次合并，不指功能提交 03e24c7，也不指改针提交
# 000f487 = PR #218 的合并提交：空值或冲突比分改回识别器合法比分
#           + 31 表按真实市场报价计数，市场盘没有的格如实披露
#           + 缺会话只跳过当次；用户「分析」等当前轮结束再执行
#           针指这次合并，不指功能提交 06b5520，也不指改针提交
# 54b23d0 = PR #221 的合并提交：四层评分认全总进球档键，缺档点名披露
#           + 复盘和 12:00 报告改读同一套完场与接口数据
#           + 6 球只对 6 球档，7 球和 7+ 不并进 6 球档
#           针指这次合并，不指功能提交 928cb28，也不指改针提交
# 6453018 = PR #223 的合并提交：市热市短改用分桶相对去水概率差
#           + 主盘 ±0.08、中盘 ±0.14、尾盘 ±0.25，正好等于阈值记中性
#           + 缺盘缺项保持既有缺口，不回退到旧绝对差
#           针指这次合并，不指功能提交 54d290f，也不指改针提交
# bafc642 = PR #225 的合并提交：高波动需校准仍出两个精确比分
#           + 竞彩让球只读已取到的让胜、让平、让负报价
#           + 雷克斯汉姆等队名写入对照表，缺赔率仍判无效
#           针指这次合并，不指功能提交 e23738e，也不指改针提交
$PinCommit = '95f2f582bb7b282f3243ed72704bb1d7d0c81c26'
$RepoSlug = 'jiafang81yifang/FLAnalyzer'
$AppName = 'app_v84_hermes.py'
$ConfigName = 'configure_blade_quant.ps1'
# 独立抓取器 + 它复用的模块。安装器只下发 app 与向导，所以这两个文件必须单独取：
# okooo_jczq_scraper.py 在模块级 import okooo_mobile_cs 的私有符号（_http_attempt 等），
# 磁盘上没有同名 .py 时它会撞上 app 里的内嵌副本，而内嵌副本没有这些新符号。
$ScraperName = 'okooo_jczq_scraper.py'
$ScraperDepName = 'okooo_mobile_cs.py'
# 浏览器依赖清单（只有 playwright 一行）。`--sniff-okooo` 的提示会照抄
# `-m pip install -r requirements-browser.txt`，所以这个文件必须真的落在安装目录里。
#
# 它**不是必修依赖**：主程序与 `--diagnose` 都不需要 playwright（嗅探器只在 `run()`
# 里惰性导入），`requirements-browser.txt` 里的 `playwright>=1.40` 也不进
# `$DepsImportList`，所以不装浏览器的用户不会因为缺这个文件而装不下去。
# 下载走可缺省分支：取不到只提示一句并跳过，`install_hint()` 会自动退回
# `-m pip install playwright`（那条在任意目录都能跑）。
$BrowserReqName = 'requirements-browser.txt'
$DepsImportList = 'streamlit, pandas, numpy, requests, plotly, schedule, openai, scipy, bs4, httpx, urllib3, tornado'

$RunClock = [System.Diagnostics.Stopwatch]::StartNew()

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg) { Write-Host "    OK  $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "    !   $msg" -ForegroundColor Yellow }
function Write-Note($msg) { Write-Host "    $msg" -ForegroundColor Gray }
function Fail($msg) {
    Write-Host ""
    Write-Host "安装未完成：$msg" -ForegroundColor Red
    Write-Host ""
    exit 1
}

# ---------- 1. 目标目录 ----------
# 优先沿用已存在的 C:\DevProjects，避免程序散落在不同位置。
$InstallDir = $env:BLADE_INSTALL_DIR
if (-not $InstallDir) {
    if (Test-Path 'C:\DevProjects') {
        $InstallDir = 'C:\DevProjects\blade-quant'
    } else {
        $InstallDir = Join-Path $HOME 'blade-quant'
    }
}
$DirExisted = Test-Path $InstallDir
Write-Step "安装目录：$InstallDir"

# Windows 的 venv 是 Scripts\python.exe；其它平台是 bin/python。
# 这样同一个脚本在非 Windows 上也能跑（便于自动化验证），Windows 行为不变。
$OnWindows = ($env:OS -eq 'Windows_NT')
$VenvDir = Join-Path $InstallDir '.venv'
if ($OnWindows) {
    $VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
} else {
    $VenvPython = Join-Path $VenvDir 'bin/python'
}
$AppFile = Join-Path $InstallDir $AppName
$ConfigScript = Join-Path $InstallDir $ConfigName
$ScraperFile = Join-Path $InstallDir $ScraperName
$ScraperDepFile = Join-Path $InstallDir $ScraperDepName
$BrowserReqFile = Join-Path $InstallDir $BrowserReqName
$StartBat = Join-Path $InstallDir 'start.cmd'
$ConfigEnv = Join-Path $InstallDir 'config.env'

# ---------- 2. 判断是全新安装还是刷新 ----------
# 只看 .venv\Scripts\python.exe 在不在；在就当已有安装。
# 但 venv 本身可能坏了（Python 被升级/删除），所以再让它跑一句，跑不起来就退回全量安装。
$IsRefresh = $false
if ($DirExisted -and (Test-Path $VenvPython)) {
    $venvProbe = & $VenvPython -c "import sys;print(sys.version_info[0])" 2>$null
    if ($LASTEXITCODE -eq 0 -and $venvProbe -eq '3') {
        $IsRefresh = $true
    }
}

if ($IsRefresh) {
    Write-Host ""
    Write-Host "=====================================================" -ForegroundColor DarkCyan
    Write-Host "  刷新已有安装（复用 .venv，不动 config.env）" -ForegroundColor Cyan
    Write-Host "=====================================================" -ForegroundColor DarkCyan
    Write-Ok "复用 .venv，跳过创建虚拟环境"
} else {
    Write-Host ""
    Write-Host "=====================================================" -ForegroundColor DarkCyan
    Write-Host "  全新安装" -ForegroundColor Cyan
    Write-Host "=====================================================" -ForegroundColor DarkCyan
}

if (-not $DirExisted) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}
Set-Location $InstallDir

# ---------- 3. 检查 Python（只有要建 venv 时才需要） ----------
if (-not $IsRefresh) {
    Write-Step "检查 Python"
    $python = $null
    foreach ($cand in @('python', 'python3', 'py')) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        if ($cand -eq 'py') {
            $ver = & py -3 -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            $exe = 'py'
            $argsBase = @('-3')
        } else {
            $ver = & $cand -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            $exe = $cand
            $argsBase = @()
        }
        if ($LASTEXITCODE -eq 0 -and $ver) {
            $major, $minor = $ver.Split('.')
            if ([int]$major -eq 3 -and [int]$minor -ge 10) {
                $python = $exe
                $pyArgs = $argsBase
                Write-Ok "Python $ver ($exe)"
                break
            }
            Write-Warn "$cand 是 Python $ver，需要 3.10 或更高"
        }
    }

    if (-not $python) {
        Write-Host ""
        Write-Host "这台机器没有可用的 Python 3.10+。" -ForegroundColor Yellow
        Write-Host "请先装 Python（勾选 Add python.exe to PATH）：" -ForegroundColor Yellow
        Write-Host "    https://www.python.org/downloads/windows/" -ForegroundColor Yellow
        Write-Host ""
        Write-Host "装好后重新运行这条命令即可，脚本会自动接管剩下所有步骤。" -ForegroundColor Yellow
        Write-Host ""
        try {
            Start-Process 'https://www.python.org/downloads/windows/'
        } catch { }
        exit 1
    }

    # ---------- 4. 建 venv ----------
    if (-not (Test-Path $VenvPython)) {
        Write-Step "创建虚拟环境"
        & $python @pyArgs -m venv $VenvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
            Fail "虚拟环境创建失败。可能是 Python 安装缺少 venv 组件，重装 Python 时保留默认选项即可。"
        }
        Write-Ok ".venv"
    } else {
        Write-Ok ".venv 已存在，复用"
    }
}

# ---------- 5. 探测本机代理 ----------
# pip 和下载都会继承系统代理。Clash 没开时代理会拒绝连接（WinError 10061），
# 所以只在代理端口真的监听时才用它，否则显式绕过系统代理直连。
$proxyAlive = $false
$aliveProxy = ''
foreach ($port in @(7890, 7897, 10809, 1080)) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $ar = $c.BeginConnect('127.0.0.1', $port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(300, $false) -and $c.Connected) {
            $proxyAlive = $true
            $aliveProxy = "http://127.0.0.1:$port"
            $c.Close()
            break
        }
        $c.Close()
    } catch { }
}
if ($proxyAlive) {
    Write-Ok "代理可用：$aliveProxy"
    $env:HTTP_PROXY = $aliveProxy
    $env:HTTPS_PROXY = $aliveProxy
} else {
    Write-Warn "本机代理未运行，本次安装直连（已忽略系统代理设置）"
    $env:HTTP_PROXY = ''
    $env:HTTPS_PROXY = ''
    $env:ALL_PROXY = ''
}

# ---------- 6. 安装依赖 ----------
$packages = @(
    'streamlit', 'pandas', 'numpy', 'requests', 'plotly', 'schedule',
    'openai', 'scipy', 'beautifulsoup4', 'httpx', 'urllib3', 'tornado',
    'scikit-learn'
)
$pipCommon = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input')
$mirror = 'https://pypi.tuna.tsinghua.edu.cn/simple'
$proxyFlag = if ($proxyAlive) { @('--proxy', $aliveProxy) } else { @('--proxy', '') }

function Invoke-Pip($pipArgs) {
    & $VenvPython @pipArgs 2>&1 | ForEach-Object {
        if ($_ -match '^\s*(WARNING|ERROR)') { Write-Host "    $_" -ForegroundColor DarkYellow }
    }
    return $LASTEXITCODE
}

# 真的能 import 才算装好，避免 pip 报成功但包不完整。
# 刷新时先跑这一句：已经满足就完全跳过 pip，省掉最慢的一步。
& $VenvPython -c "import $DepsImportList; print('deps ok')" 2>$null | Out-Null
$depsReady = ($LASTEXITCODE -eq 0)

if ($depsReady) {
    Write-Step "依赖"
    Write-Ok "依赖已满足，跳过安装"
} else {
    Write-Step "安装依赖（首次约 2-5 分钟）"

    Write-Host "    升级 pip..."
    $code = Invoke-Pip (@($pipCommon[0], $pipCommon[1], 'install', '--upgrade', 'pip', '--quiet') + $proxyFlag)
    if ($code -ne 0) {
        Write-Warn "pip 升级跳过，继续安装依赖"
    }

    Write-Host "    安装依赖包..."
    $code = Invoke-Pip (@($pipCommon) + $proxyFlag + $packages)
    if ($code -ne 0) {
        Write-Warn "官方源失败，改用清华镜像"
        $code = Invoke-Pip (@($pipCommon) + $proxyFlag + @('-i', $mirror) + $packages)
    }
    if ($code -ne 0) {
        Write-Warn "带代理再试一次"
        $code = Invoke-Pip (@($pipCommon) + @('-i', $mirror) + @('--proxy', 'http://127.0.0.1:7890') + $packages)
    }
    if ($code -ne 0) {
        Fail "依赖安装失败。请打开 Clash 后重跑这条命令，或检查网络。"
    }

    & $VenvPython -c "import $DepsImportList; print('deps ok')"
    if ($LASTEXITCODE -ne 0) {
        Fail "依赖装上了但导入失败，请把上面的错误发给我。"
    }
    Write-Ok "依赖就绪"
}

# ---------- 7. 下载程序与配置向导 ----------
function Save-RemoteFile {
    # 用 HttpWebRequest 而不是 Invoke-WebRequest：Windows PowerShell 5.1 的
    # Invoke-WebRequest 没有 -NoProxy 参数，传了就报参数绑定错误，直连分支必然失败。
    # 这里显式设置 Proxy（$null = 绕过系统代理），5.1 和 7 行为一致。
    param([string]$Url, [string]$OutFile, [string]$ProxyUrl = '', [int]$TimeoutSec = 60)

    $request = [System.Net.WebRequest]::Create($Url)
    $request.Method = 'GET'
    $request.Timeout = $TimeoutSec * 1000
    $request.ReadWriteTimeout = $TimeoutSec * 1000
    $request.UserAgent = 'blade-quant-installer/1.0'
    if ($ProxyUrl -ne '') {
        $request.Proxy = New-Object System.Net.WebProxy($ProxyUrl)
    } else {
        $request.Proxy = $null
    }

    $response = $null
    $inStream = $null
    $outStream = $null
    try {
        $response = $request.GetResponse()
        $inStream = $response.GetResponseStream()
        $outStream = [System.IO.File]::Create($OutFile)
        $inStream.CopyTo($outStream)
    } finally {
        if ($null -ne $outStream) { try { $outStream.Close() } catch { } }
        if ($null -ne $inStream) { try { $inStream.Close() } catch { } }
        if ($null -ne $response) { try { $response.Close() } catch { } }
    }
}

function Get-RemoteArtifact {
    # 依次尝试：本机代理 → 直连 → 7890，每个代理再试 GitHub raw 与 jsDelivr 镜像。
    # raw.githubusercontent.com 在国内经常连不上，镜像能救回来。
    #
    # 刚 push 完的 commit 偶尔会先在 CDN 上返回 404（缓存了负结果，几十秒后自愈），
    # 所以每个 URL 都重试几轮再放弃，别让用户因为这种瞬时状态重装。
    param([string]$FileName, [string]$OutFile, [double]$MinMb = 0)

    $urls = @(
        "https://raw.githubusercontent.com/$RepoSlug/$PinCommit/$FileName",
        "https://cdn.jsdelivr.net/gh/$RepoSlug@$PinCommit/$FileName"
    )
    $proxyCandidates = @()
    if ($proxyAlive) { $proxyCandidates += $aliveProxy }
    $proxyCandidates += ''
    $proxyCandidates += 'http://127.0.0.1:7890'

    for ($round = 1; $round -le 3; $round++) {
        foreach ($proxy in $proxyCandidates) {
            foreach ($url in $urls) {
                try {
                    Save-RemoteFile -Url $url -OutFile $OutFile -ProxyUrl $proxy -TimeoutSec 60
                    if (-not (Test-Path -LiteralPath $OutFile)) { continue }
                    $bytes = (Get-Item $OutFile).Length
                    if ($bytes -le 0) { continue }
                    if ($MinMb -gt 0) {
                        $mb = [math]::Round($bytes / 1MB, 2)
                        if ($mb -lt $MinMb) {
                            # 明显被截断，换下一条再试。
                            continue
                        }
                    }
                    return $true
                } catch { }
            }
        }
        if ($round -lt 3) {
            Write-Note "第 $round 轮下载失败，等 5 秒重试（CDN 刚发布的 commit 可能要一会儿才可用）"
            Start-Sleep -Seconds 5
        }
    }
    return $false
}

Write-Step "下载程序"
if (-not (Get-RemoteArtifact -FileName $AppName -OutFile $AppFile -MinMb 2.0)) {
    Fail "下载 app_v84_hermes.py 失败。请检查网络，或打开 Clash 后重跑这条命令。"
}
$sizeMb = [math]::Round((Get-Item $AppFile).Length / 1MB, 2)
Write-Ok "$AppName ($sizeMb MB)"

Write-Step "下载配置向导"
if (-not (Get-RemoteArtifact -FileName $ConfigName -OutFile $ConfigScript)) {
    Fail "下载 configure_blade_quant.ps1 失败。请检查网络，或打开 Clash 后重跑这条命令。"
}
$cfgKb = [math]::Round((Get-Item $ConfigScript).Length / 1KB, 1)
Write-Ok "$ConfigName ($cfgKb KB)"

Write-Step "下载独立抓取器"
# 抓取器是给用户手动跑的 CLI（python okooo_jczq_scraper.py --html ...）。
# 它依赖同目录下真实的 okooo_mobile_cs.py，所以两个文件都要落盘。
#
# 覆盖语义：这两个文件**每次安装/刷新都无条件覆盖**（Save-RemoteFile 用
# [System.IO.File]::Create，会截断重写）。理由：抓取器在模块级绑定
# okooo_mobile_cs 的私有符号（_http_attempt 等），用户本地若残留一个改过或
# 旧版的同名文件，抓取器会在 import 阶段直接崩，而且失败原因看起来像代码 bug。
# 程序化依赖不做「保留用户改动」——要改请改仓库或另存副本，不要改这两个文件。
# config.env / knowledge_base 是用户数据，走的是「已存在就不动」的相反语义。
if (-not (Get-RemoteArtifact -FileName $ScraperName -OutFile $ScraperFile)) {
    Fail "下载 okooo_jczq_scraper.py 失败。请检查网络，或打开 Clash 后重跑这条命令。"
}
Write-Ok "$ScraperName"
if (-not (Get-RemoteArtifact -FileName $ScraperDepName -OutFile $ScraperDepFile)) {
    Fail "下载 okooo_mobile_cs.py 失败。请检查网络，或打开 Clash 后重跑这条命令。"
}
Write-Ok "$ScraperDepName"

# 浏览器依赖清单：可缺省。`--sniff-okooo` 的提示会照抄 `-r requirements-browser.txt`，
# 所以要把它放到安装目录里；取不到只提示并跳过，不能 Fail，否则整台机器装不下去
# （嗅探器是可选工具，主程序与 --diagnose 都不需要它）。
# 覆盖语义与抓取器一致：每次都无条件取，保证内容与当前发布一致。
if (Get-RemoteArtifact -FileName $BrowserReqName -OutFile $BrowserReqFile) {
    Write-Ok "$BrowserReqName"
} else {
    Write-Note "$BrowserReqName 未取到，跳过；嗅探器提示会改用 -m pip install playwright"
}

# ---------- 8. 校验程序文件 ----------
Write-Step "校验程序文件"
& $VenvPython -c "import py_compile,sys; py_compile.compile(r'$AppFile', doraise=True); print('compile ok')"
if ($LASTEXITCODE -ne 0) {
    Fail "程序文件校验失败，可能下载时被截断，请重试。"
}
Write-Ok "app_v84_hermes.py 语法校验通过"

# 向导用 PowerShell 自己的解析器校验：5.1 和 7 都有这个类型，不需要额外进程。
# 解析通过还不够：下载被截断时可能刚好停在某个完整语句上，语法依然合法，
# 所以再检查体积下限和几个必须存在的锚点，双重保险。
$cfgBytes = (Get-Item $ConfigScript).Length
if ($cfgBytes -lt 8192) {
    Fail "configure_blade_quant.ps1 只有 $cfgBytes 字节，明显不完整，请重试。"
}
$cfgText = [System.IO.File]::ReadAllText($ConfigScript, [System.Text.Encoding]::UTF8)
foreach ($anchor in @('Save-ConfigEnv', 'Test-TelegramToken', '/user/balance', '--check')) {
    if ($cfgText.IndexOf($anchor) -lt 0) {
        Fail "configure_blade_quant.ps1 缺少必要内容（$anchor），可能下载不完整，请重试。"
    }
}
$parseErrors = $null
$parseTokens = $null
try {
    [void][System.Management.Automation.Language.Parser]::ParseFile($ConfigScript, [ref]$parseTokens, [ref]$parseErrors)
} catch {
    Fail "向导文件无法解析：$($_.Exception.Message)"
}
if ($null -ne $parseErrors -and $parseErrors.Count -gt 0) {
    $first = $parseErrors[0]
    Fail "向导文件第 $($first.Extent.StartLineNumber) 行有语法错误：$($first.Message)"
}
Write-Ok "configure_blade_quant.ps1 解析通过"

# ---------- 8b. 知识库 ----------
# 技能匹配引擎需要 knowledge_base\statistical_skills.json 与 strategy_skills.json。
# 没有就只是「本场不激活技能」，但正常安装不该是这个状态，所以在这里补种。
# API-Football 补源需要 knowledge_base\team_name_map.json 与 league_map.json
# （队名 / 联赛对照表）；程序缺文件时会回落内嵌副本，这里落盘是为了用户能看到、能改。
# 四份都取自程序本体的内嵌数据，不下载。
# 已存在且能解析、有内容的 JSON 一个字节都不动（用户可能自己改过技能或对照表）。
Write-Step "知识库"
$KbDir = Join-Path $InstallDir 'knowledge_base'
if (-not (Test-Path $KbDir)) {
    New-Item -ItemType Directory -Path $KbDir -Force | Out-Null
}
$KbHelper = Join-Path $InstallDir '.kb_seed_helper.py'
$KbScript = @'
"""Seed knowledge_base from the app's built-in skills and lookup tables without importing the app.

Reading `_SEED_SKILLS` with ast keeps this offline: importing app_v84_hermes
would boot Streamlit and print its warnings into the installer output.
"""
import ast
import json
import os
import sys

install_dir, kb_dir = sys.argv[1], sys.argv[2]
app_path = os.path.join(install_dir, 'app_v84_hermes.py')

seeds = {}
tree = ast.parse('')
try:
    with open(app_path, 'r', encoding='utf-8') as handle:
        tree = ast.parse(handle.read(), filename=app_path)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != 'SkillMatchingEngine':
            continue
        for item in node.body:
            targets = []
            if isinstance(item, ast.Assign):
                targets = item.targets
            elif isinstance(item, ast.AnnAssign):
                targets = [item.target]
            if not any(isinstance(t, ast.Name) and t.id == '_SEED_SKILLS' for t in targets):
                continue
            value = item.value
            if isinstance(value, ast.Constant):
                seeds = json.loads(value.value)
            elif isinstance(value, ast.Dict):
                seeds = ast.literal_eval(value)
            break
        break
except (OSError, SyntaxError, ValueError) as exc:
    sys.stderr.write('seed_read_failed:' + type(exc).__name__ + ':' + str(exc)[:160] + '\n')

results = []
for name in ('statistical_skills.json', 'strategy_skills.json'):
    path = os.path.join(kb_dir, name)
    skills = seeds.get(name) or []
    ok = False
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            ok = isinstance(data, dict) and isinstance(data.get('skills'), list) and bool(data['skills'])
        except (OSError, ValueError):
            ok = False
    if ok:
        continue
    if not skills:
        results.append(name + '(无内置技能)')
        continue
    try:
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'schema_version': 1, 'kind': name.replace('.json', ''),
                       'note': '由安装脚本补种；可直接编辑，重启生效。', 'skills': skills},
                      handle, ensure_ascii=False, indent=2)
        results.append(name + '(已补种)')
    except OSError as exc:
        results.append(name + '(写入失败:' + type(exc).__name__ + ')')

# team_name_map.json / league_map.json: API-Football 的队名与联赛对照表。
# 数据取自 app 内嵌的 api_football_fixtures 模块（_sources 里那一份），不联网。
# 只执行这一个纯标准库模块，不导入 app 本体；写盘语义由模块自己的
# seed_map_files 决定写盘语义：缺失/损坏/空表 → 整份补种；能解析 → **合并**
# （内嵌表 ∪ 文件表，同名键以内嵌为准，文件独有键保留），合并后有变化才写。
# 老版本留下的 145 队旧表因此会升级到当前内嵌表，用户自己加的队不会被删。
try:
    module_source = ''
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == '_sources' for t in node.targets):
            continue
        if isinstance(node.value, ast.Dict):
            for key_node, value_node in zip(node.value.keys, node.value.values):
                if (isinstance(key_node, ast.Constant) and key_node.value == 'api_football_fixtures'
                        and isinstance(value_node, ast.Constant)):
                    module_source = value_node.value
        break
    seed_maps = None
    if module_source:
        namespace = {'__name__': 'api_football_fixtures', '__file__': '<embedded:api_football_fixtures>'}
        exec(compile(module_source, '<embedded:api_football_fixtures>', 'exec'), namespace)
        seed_maps = namespace.get('seed_map_files')
    if callable(seed_maps):
        results.extend(seed_maps(kb_dir))
    else:
        results.append('team_name_map.json/league_map.json(程序版本无内置对照表)')
except Exception as exc:
    results.append('team_name_map.json/league_map.json(补种失败:' + type(exc).__name__ + ')')
print('KB_SEED:' + ('; '.join(results) if results else 'ok'))

'@
[System.IO.File]::WriteAllText($KbHelper, $KbScript, (New-Object System.Text.UTF8Encoding($false)))
$KbOutput = & $VenvPython $KbHelper $InstallDir $KbDir 2>&1
$KbCode = $LASTEXITCODE
Remove-Item $KbHelper -Force -ErrorAction SilentlyContinue
# 辅助脚本只回一行，以 KB_SEED: 开头，避免和程序自身的输出混在一起。
$KbText = ("$KbOutput" -split "`n" | Where-Object { $_ -match 'KB_SEED:' } | Select-Object -Last 1)
if ($KbText) { $KbText = $KbText.Trim() } else { $KbText = '' }
if ($KbCode -eq 0 -and $KbText -eq 'KB_SEED:ok') {
    Write-Ok "knowledge_base 已就绪（技能库 2 份 + API-Football 队名/联赛对照表 2 份均已存在且非空）"
} elseif ($KbCode -eq 0 -and $KbText) {
    Write-Ok ("knowledge_base " + $KbText.Substring('KB_SEED:'.Length))
} else {
    Write-Warn "knowledge_base: $KbOutput（程序仍会继续：技能库缺失按「本场未激活技能」，对照表缺失按内嵌副本）"
}

# ---------- 9. 启动脚本 ----------
# 只有检测到本机代理端口真的在监听时才写默认代理，避免 Clash 没开时拖慢抓取。
$proxyLine = ''
foreach ($port in @(7890, 7897, 10809, 1080)) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $connect = $client.BeginConnect('127.0.0.1', $port, $null, $null)
        $ok = $connect.AsyncWaitHandle.WaitOne(300, $false)
        if ($ok -and $client.Connected) {
            $proxyLine = "if not defined OKOOO_PROXY set `"OKOOO_PROXY=http://127.0.0.1:$port`""
            Write-Ok "检测到本机代理 127.0.0.1:$port，已写入启动脚本"
            $client.Close()
            break
        }
        $client.Close()
    } catch { }
}
if (-not $proxyLine) {
    Write-Warn "未检测到本机代理，启动脚本走直连"
}

# .cmd 用 ASCII 写，避免 cmd.exe 被 UTF-8 BOM 干扰。
# config.env（由 configure_blade_quant.ps1 生成）存在时先逐行导入成环境变量；
# 解析失败只是跳过那一行，绝不让启动失败。config.env 里没写 OKOOO_PROXY 时，
# 上面那个按探测结果生成的默认代理值才生效（if not defined），不会覆盖用户设置。
# Batch cannot compare against a bare single quote inside an array literal, so
# that one line is assembled from the quote characters to stay readable.
$DQ = [string][char]34
$SQ = [string][char]39
$sqStripLine = 'if ' + $DQ + '%_bv:~0,1%' + $DQ + '==' + $DQ + $SQ + $DQ +
    ' if ' + $DQ + '%_bv:~-1%' + $DQ + '==' + $DQ + $SQ + $DQ + ' set "_bv=%_bv:~1,-1%"'
$batLines = @(
    '@echo off',
    'chcp 65001 >nul',
    'cd /d "%~dp0"',
    'setlocal EnableExtensions',
    '',
    'rem Load optional user configuration. Any parse problem is ignored.',
    'if exist "config.env" call :blade_load_config "config.env"',
    '',
    $proxyLine,
    '',
    '".venv\Scripts\python.exe" -m streamlit run app_v84_hermes.py',
    'pause',
    'exit /b 0',
    '',
    ':blade_load_config',
    'if not exist "%~1" exit /b 0',
    'for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%~1") do call :blade_set_var "%%A" "%%B"',
    'exit /b 0',
    '',
    ':blade_set_var',
    'set "_bk=%~1"',
    'set "_bv=%~2"',
    'if "%_bk%"=="" goto :blade_set_var_done',
    'if not "%_bk%"=="%_bk: =%" goto :blade_set_var_done',
    'if not "%_bk%"=="%_bk:#=%" goto :blade_set_var_done',
    'if "%_bv%"=="" goto :blade_set_var_done',
    'if "%_bv:~0,1%"=="""" if "%_bv:~-1%"=="""" set "_bv=%_bv:~1,-1%"',
    $sqStripLine,
    'set "%_bk%=%_bv%"',
    ':blade_set_var_done',
    'set "_bk="',
    'set "_bv="',
    'goto :eof'
) | Where-Object { $_ -ne '' }
[System.IO.File]::WriteAllLines($StartBat, $batLines, (New-Object System.Text.UTF8Encoding($false)))
Write-Ok "start.cmd 已更新（会加载 config.env）"

# ---------- 10. 自检 ----------
Write-Step "运行自检"
# 中文乱码（`鉁?[ML寮曟搸]`）是 UTF-8 字节被按 GBK 解释。两侧都要设：
#   * 子进程侧：PYTHONIOENCODING 让 Python 一定用 UTF-8 写 stdout；
#   * 本进程侧：$OutputEncoding 决定 PowerShell **捕获**原生程序输出时用哪种
#     编码解码，[Console]::OutputEncoding 决定再往控制台写时用哪种。
# 只设前者时，PowerShell 仍可能按 OEM 代码页(936)解码，于是照样是乱码。
# 注：本机没有 pwsh，$OutputEncoding / [Console]::OutputEncoding 两行**未经
# 实测**，依据是 PowerShell 文档里这两个变量的职责划分；PYTHONIOENCODING 的
# 效果由 Python 侧单测与 full_audit 的 console:* 守卫钉住。
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }
try { $OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }
$diagnoseOutput = & $VenvPython $AppFile --diagnose 2>&1
$diagnoseOutput | ForEach-Object { Write-Host "    $_" }
if ($LASTEXITCODE -ne 0) {
    Fail "自检未通过，请把上面的输出发给我。"
}
$dbLine = $diagnoseOutput | Where-Object { $_ -match 'DB|数据库' } | Select-Object -First 1
if ($dbLine) { Write-Ok "数据库已初始化：$dbLine" }

# ---------- 11. 配置向导可用性 ----------
# --check 只读不写，跑一次证明向导在这个目录里真的能执行。
$psHostExe = 'powershell'
$cfgCmd = Get-Command 'powershell' -ErrorAction SilentlyContinue
if (-not $cfgCmd) { $cfgCmd = Get-Command 'pwsh' -ErrorAction SilentlyContinue }
if ($cfgCmd) { $psHostExe = $cfgCmd.Source }

Write-Step "检查配置向导"
$checkOutput = & $psHostExe -NoProfile -ExecutionPolicy Bypass -File $ConfigScript -InstallDir $InstallDir --check 2>&1
$checkCode = $LASTEXITCODE
$checkOutput | ForEach-Object { Write-Host "    $_" }
if ($checkCode -ne 0) {
    Fail "配置向导无法运行（退出码 $checkCode）。请把上面的输出发给我。"
}
Write-Ok "configure_blade_quant.ps1 可以正常执行"

# ---------- 12. 汇总 ----------
$RunClock.Stop()
$elapsed = [math]::Round($RunClock.Elapsed.TotalSeconds, 1)

Write-Host ""
if ($IsRefresh) {
    Write-Host "刷新完成（耗时 $elapsed 秒）。" -ForegroundColor Green
} else {
    Write-Host "安装完成（耗时 $elapsed 秒）。" -ForegroundColor Green
}
Write-Host ""
Write-Host "  程序：$AppFile"
Write-Host "  启动：双击 $StartBat"
Write-Host "  体检：$VenvPython `"$AppFile`" --diagnose"
Write-Host "  市场源：$VenvPython `"$AppFile`" --check-api-football"
if (Test-Path $ConfigEnv) {
    Write-Host "  配置：$ConfigEnv（已保留，未改动）" -ForegroundColor Gray
}
Write-Host ""

Write-Host "配置 Telegram / DeepSeek 请运行 configure_blade_quant.ps1。" -ForegroundColor Cyan
Write-Host "配置 API-Football（市场数据补充源）同样在这个向导里。" -ForegroundColor Cyan
Write-Host "下一步（复制这一行运行）：" -ForegroundColor White
Write-Host ""
Write-Host "  $psHostExe -NoProfile -ExecutionPolicy Bypass -File `"$ConfigScript`"" -ForegroundColor Yellow
Write-Host ""
Write-Note "只看配置状态：在上面的命令末尾加 --check"
Write-Host ""

$answer = Read-Host "现在就启动吗？(Y/n)"
if ($answer -ne 'n' -and $answer -ne 'N') {
    Set-Location $InstallDir
    & $StartBat
}
