# WLFI / Dolomite 借贷状态核查

## 最新更新（2026-12-01）

最新 Dolomite Ethereum 子图快照：区块 `26,532,537`，约 11:20 CST。以下新增核查优先于后文 02:20 UTC 的早期快照。

### 核心结论

- Dolomite 的 WLFI 抵押相关头寸分属两个市场，不能把代币数量直接相加：原生 `WLFI` 约 **50.5 亿枚**，子图估值约 **7,590 万美元**；另有名为 **World Liberty Financial Custodial Asset** 的 `WLFIcx`，约 **61.5 亿枚**，估值约 **1.08 亿美元**。
- 最新快照有约 **8,424 万枚 USD1** 的借款余额，对应约 **8,412 万枚**供应余额；按子图借款余额/供应余额计算约 **100.1%**。这里是账面余额比，不等于可提款现金的精确读数。
- 当前仍有两个大额 WLFI 相关 USD1 借款账户：`0x44a681...655fad` 以约 **49.9 亿枚原生 WLFI** 抵押，欠约 **996 万 USD1**；`0xdc388a...00d4e` 以约 **55.4 亿枚 WLFIcx** 抵押，欠约 **2,846 万 USD1**。后者地址的控制人未由链上资料确认。
- 其他大额借款仍在：`0x310766...00c1f` 欠约 **4,534 万 USD1**；其 11 月 28 日账户快照显示抵押品包括约 **2,121 枚 BTCcx**。该地址与 WLFI 项目方的关系未经证实。
- `0x5be9...57dbb` 当前 Dolomite 账户未见 USD1 负债；其中约 **1,448 WETH** 和 **853 万 USDC** 仍是 Dolomite 账户内的供应余额，不代表其钱包总资产或链下资产。
- 最新全池借款余额仍约 **8,424 万 USD1**，供应余额约 **8,412 万 USD1**，比率仍约 **100.1%**。从 12 月 1 日 02:07 CST 的还款序列前快照到本快照，借款下降约 **2,130 万 USD1**，供应余额也下降约 **2,130 万 USD1**，所以池子的账面可用余量没有明显变宽。

### 地址身份

- `0x44a681...655fad` 与战略储备 Safe `0x5be9...57dbb` 都是 Ethereum Safe 多签，阈值均为 **3/5**，且五个 owner 地址完全相同。这支持两者由同一组操作方控制，但 Safe Gateway 和区块浏览器没有给这些 owner 标注现实姓名；不能据此断言具体个人身份或特朗普家族关联。
- `0xdc388...00d4e` 在 Ethereum 上没有合约代码，是普通 EOA；Safe Gateway 不存在对应 Safe 记录，Blockscout 未显示 ENS 或公开名称标签。当前链上证据只能确认它持有 WLFIcx 抵押并借出 USD1，不能确认其属于 WLFI 团队或某个具名机构。

### 大跌阶段与还款前状态

| 快照 | USD1 供应 / 借款 | 相关头寸及风险 |
| --- | --- | --- |
| 11 月 28 日 18:10 CST，区块 `26,513,042` | 约 **1.680 亿 / 1.680 亿 USD1**，借款/供应约 **100.04%**；子图标价约 **1.667 亿 / 1.668 亿美元** | 四个最大地址合计约 **1.653 亿 USD1**，约占全池 **98%**。其中 `0x5be9` 欠约 **6,014 万**，`0x310766` 欠约 **4,524 万**，`0x44a681` 欠约 **3,150 万**，`0xdc388` 欠约 **2,840 万**。 |
| 12 月 1 日 02:07 CST（11 月 30 日 18:07 UTC）、还款序列前，区块 `26,529,783` | 约 **1.055 亿 / 1.055 亿 USD1**，账面比约 **100.1%** | 原生 WLFI 子图隐含单价由 11 月 28 日约 **$0.0205** 降至约 **$0.0124**，跌约 **40%**。`0x5be9` 欠约 **973 万**；`0x44a681` 抵押 **49.9 亿 WLFI**、欠约 **2,154 万**；`0xdc388` 抵押 **55.4 亿 WLFIcx**、欠约 **2,845 万**；`0x310766` 欠约 **4,533 万**。 |
| 12 月 1 日 11:20 CST，区块 `26,532,537` | 约 **8,424 万 / 8,412 万 USD1**，账面比约 **100.1%** | `0x5be9` 的 USD1 负债已清零；`0x44a681` 仍欠约 **996 万**；`0xdc388` 仍欠约 **2,846 万**；`0x310766` 仍欠约 **4,534 万**。 |

11 月 28 日的 `0x44a681` 仓位约有 **3.99 十亿 WLFI**，按当时子图价格估值约 **8,190 万美元**，USD1 债务约 **3,150 万美元**；粗略抵押价值/债务约 **2.6 倍**。该市场 `marginPremium` 为 27.5%，按 Dolomite 风险公式估算，WLFI 价格还需从当时子图价下跌约 **42%** 才触及静态维持线。

同一时点，`0xdc388` 持有约 **27.6 亿 WLFIcx**，估值约 **5,660 万美元**，欠约 **2,820 万美元等值 USD1**，粗略抵押价值/债务约 **2.0 倍**。WLFIcx 的 `marginPremium` 为 41.67%，对应静态抵押要求约 166.7%；简化估算其价格再跌约 **17%** 即会接近清算线，触线价约 **$0.0170**，是当时更紧的单笔头寸。到 12 月 1 日 02:07 CST，该地址 WLFIcx 抵押量已增至约 **55.4 亿枚**，同一笔债务的静态缓冲因此扩大。

同日另有 `0xc1338e...c66522` 约 **6.10 亿 WLFIcx** 抵押，借款是约 **278 万 USDC Par**，不是 USD1；它不计入上述 USD1 池借款，但说明 WLFIcx 还有其他借款头寸。

`0x5be9` 在 11 月 28 日另一个 USD1 借款账户欠约 **6,014 万 USD1**，同一账户抵押约 **6,123 万 USDC、10 亿 WLFI 和 5,139 WETH**；按子图估值粗略合计抵押约 **9,000 万美元**，毛抵押覆盖约 **1.5 倍**。这不是“净资产可随意互抵”的完整公司资产负债表，Dolomite 的不同 margin account 不能简单跨账户净额抵销。该 Safe 还存在另一个独立账户，随后由交易关闭；详见历史关闭交易。

### 如何理解风险

11 月 28 日快照不能证明相关地址已经资不抵债：原生 WLFI 大仓位尚有约 42% 的静态价格空间，WLFIcx 大仓位约 17%。市场担忧更可能来自三件事叠加：USD1 供应几乎全被借走、USD1 借款高度集中在少数账户，以及 WLFI / WLFIcx 下跌可能触发大额清算并造成额外抛压。子图价格显示原生 WLFI 从 11 月 28 日到 11 月 30 日跌约 40%，而同一时期 USD1 池借款仍约为供应余额的 100%。

还款降低了 `0x5be9` 和 `0x44a681` 的具体债务，但目前不能据此说 Dolomite USD1 池已恢复流动性：最新供应余额与借款余额几乎相等，`0xdc388` 仍欠约 2,846 万 USD1，另一个地址仍欠约 4,534 万 USD1。11 月 28 日区块 `26,513,043` 的仓位调整交易之后，子图显示 USD1 供应与借款余额各下降约 **6,042 万枚**，但借款/供应比仍约 **100.1%**。此前在区块 `26,532,237` 的直接 RPC 读取中，DolomiteMargin 主合约仅持有约 **134 USD1**；这是一小时左右前的现金余额读数，不是 11 月 28 日的历史余额。

本次核查确认了 Dolomite 账户负债和抵押量变化，但没有逐笔证明新闻所称的 ETH 卖出所得就是各笔 USD1 还款资金来源。链上余额变化可证明去杠杆发生，不足以单独验证资金路径或链外资产。

### 新增来源与复核点

1. [Dolomite 官方 Ethereum 子图](https://subgraph.api.dolomite.io/api/public/1301d2d1-7a9d-4be4-9e9a-061cb8611549/subgraphs/dolomite-ethereum/latest/gn)：查询区块 `26,513,042`、`26,529,783`、`26,532,537` 的 `tokens`、`marginAccountTokenValues`、`marginAccounts`；市场余额由 Par 和利息指数换算。
2. [Dolomite 子图 Par/Wei 折算代码](https://github.com/dolomite-exchange/dolomite-subgraph/blob/master/src/mappings/helpers/margin-helpers.ts)：复核 supply / borrow liquidity 的指数换算。
3. [Dolomite 风险参数文档](https://docs.dolomite.io/risk-management.md)：Ethereum 基础抵押率和市场 `marginPremium` 规则。WLFI 的 `marginPremium` 为 27.5%，WLFIcx 为 41.67%。
4. [原生 WLFI 合约](https://etherscan.io/token/0xda5e1988097297dcdc1f90d4dfe7909e847cbef6)、[WLFIcx 合约](https://etherscan.io/token/0x8af3b9d0e53186ae13b32fd783f42663bf48d389) 与 [USD1 合约](https://etherscan.io/token/0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d)。子图将 WLFIcx 命名为 “World Liberty Financial Custodial Asset”，与原生 WLFI 是不同市场及不同合约。
5. [11 月 28 日前一状态区块](https://etherscan.io/block/26513042)、[11 月 30 日还款序列开始前区块](https://etherscan.io/block/26529783)、[最新状态区块](https://etherscan.io/block/26532537)。
6. [0x5be9 / 0x44a 仓位关闭及内部转账交易](https://etherscan.io/tx/0x0d04b0cb5c0b98603ade02daeeca88bc5b8cae97e2178a13d56b2c163453f482)。
7. [Dolomite Ethereum 主合约地址文档](https://docs.dolomite.io/smart-contract-addresses/core-immutable.md)：用于直接读取 USD1 `balanceOf(DolomiteMargin)`。
8. [Safe Client Gateway：0x44a681 多签信息](https://safe-client.safe.global/v1/chains/1/safes/0x44a681dd2ae212e6b8ed676b793ea802c7655fad) 与 [0x5be9 多签信息](https://safe-client.safe.global/v1/chains/1/safes/0x5be9a4959308a0d0c7bc0870e319314d8d957dbb)：核验 threshold、owners 和空白名称字段。
9. [Blockscout：0xdc388 地址页](https://eth.blockscout.com/address/0xdc388af5d78f49a4bfe5cd9af4e4a25105c00d4e)：核验该地址无合约代码、ENS 或公开名称字段。

估算限制：历史价格取 Dolomite 子图在该区块的市场估值推导，不等同于全市场成交 VWAP；清算线是按静态价格、利息和风险参数估算，不是价格预测。公开 RPC 本次不提供所需的历史 `eth_call` 余额查询，因此没有把历史主合约现金余额伪装成已核实事实。

## 早期快照（2026-12-01 02:20 UTC，已由以上新快照更新）

核查时间：2026-12-01 02:20 UTC。Dolomite 官方 Ethereum 子图查询区块为 `26,532,223`（区块时间 02:17:23 UTC）；Ethereum RPC 余额读取区块为 `26,532,237`（02:20:11 UTC）。金额按链上代币数量及 Dolomite 利息指数计算，美元估值为近似值。

## 早期快照结论

- `0x5be9...57dbb` 的一笔历史 Dolomite 借款头寸已于 2026-11-28 关闭；但该地址还有另一笔打开中的账户，当前仍欠约 **122,938 USD1**，抵押品为约 **867.9 万 USDC Par** 和 **1,447.56 WETH Par**。
- `0x44a681...655fad` 的账户仍打开，抵押 **49.9 亿 WLFI**，当前债务约 **1,004.6 万 USD1**（按利息指数折算），并非已还清。其 WLFI 头寸按 Dolomite 子图估值约 **6,469 万美元**。
- 该 WLFI 仓位按 Dolomite Ethereum 当前最低抵押率及 WLFI 的市场溢价估算，需维持约 150% 抵押率；在其他条件不变的简化估算下，WLFI 从约 `$0.01296` 跌至约 `$0.00301`（约再跌 76.7%）才触及该阈值。快照下不存在接近清算的证据，但这不代表价格有支撑或后续不会继续下跌。
- USD1 市场总借款约 **8,445 万枚**，总供应余额约 **8,433 万枚**。更直接的流动性读数是：在 RPC 读取区块，Dolomite 主合约持有的 USD1 仅 **134.00298 枚**。这意味着 Dolomite 内可即时动用的 USD1 现金缓冲极薄；总供应/借款指标不是闲置现金。
- 因此，“大额还款消除了一个即时偿债压力”可以成立；“WLFI 暂时没有下跌理由、所以似乎可以做多”并不能从这些数据推出。至少另一地址仍有约 1,000 万美元级 USD1 债务，且 USD1 池几乎没有可用现金。该借款仓位当前抵押充足，不能把它描述成正在被迫卖出 WLFI。

## 地址与头寸

### 战略储备钱包 `0x5be9a4959308a0d0c7bc0870e319314d8d957dbb`

官方子图返回一笔历史头寸状态为 `CLOSED`，关闭区块 `26,513,043`，时间为 2026-11-28 10:11:11 UTC，关闭交易为 [`0x0d04b0...53f482`](https://etherscan.io/tx/0x0d04b0cb5c0b98603ade02daeeca88bc5b8cae97e2178a13d56b2c163453f482)。这支持“旧头寸已经结束”，但仅凭头寸关闭状态不应推断该 Safe 的全部负债和钱包资产都归零。

截至子图区块 `26,532,223`，同一地址另一个 Dolomite 账户仍为 `OPEN`：USD1 的 `valuePar` 为 `-113,489.4644`，USDC 为 `8,678,615.1864 Par`，WETH 为 `1,447.5617 Par`。Dolomite 子图的 Par 不是当前应还 Wei；按 USD1 借款指数 `1.0832525741` 折算，债务约为 **122,938 USD1**。

关闭交易的子图事件还记录了从该地址的 effective user 向 `0x44a681...` 的账户内部转账：**10,000,000 USD1** 和 **1,000,000,000 WLFI**。这说明两地址之间在该次 Dolomite 操作中有资产转移；它本身不能证明新闻所述的 ETH 卖出与 2,093 万美元还款金额，也不能把该转账直接解释为对外还款。

### WLFI 抵押账户 `0x44a681dd2ae212e6b8ed676b793ea802c7655fad`

该账户于 2026-04-02 开立，当前仍为 `OPEN`。子图账户余额为 `4,990,000,000 WLFI Par` 与 `-9,274,075.3766 USD1 Par`。按同一快照中的 USD1 借款指数 `1.0832525741` 折算，当前借款约为 **10,046,166 USD1**。因此基础材料中的“借出 1,000 万美元 USD1”与当前数量级相符，但它并未清偿。

Dolomite 子图给出的 WLFI 总供应量及美元估值分别约为 `5,050,377,865 WLFI` 和 `$65,469,614`，隐含单价约 `$0.01296331`。按此快照估算，该账户 49.9 亿 WLFI 约值 `$64.69m`。Ethereum 全局最低抵押率为 `117.6470588%`，WLFI 的 `marginPremium` 为 `0.275`；按照 Dolomite 文档公式，WLFI 作为抵押品对应的最低比例约为 `117.647% × (1 + 27.5%) = 150%`。该仓位当前抵押价值约为最低要求的 4.3 倍。

简化清算价估算为：`当前 USD1 债务美元值 × 150% ÷ 49.9 亿 WLFI`，约 `$0.00301/WLFI`。此估算假设 USD1 约等于 1 美元、只有该抵押和债务、风险参数与预言机价格不变；实际清算还受价格预言机、应计利息、其他账户余额及协议状态影响。

## USD1 池状态

同一子图快照中，USD1 市场借款余额约为 `84,449,845.80 USD1`，供应余额约为 `84,333,249.47 USD1`；按子图 USD 估值分别约 `$84.31m` 和 `$84.19m`。这类余额由总 Par 与相应利息指数折算，体现的是借款和供应账户余额，不代表池中还有同额可提款现金。

借款余额约为供应余额的 `100.14%`。按同一快照中 USD1 负债最高的三个 Dolomite 账户计算，其 Par 债务合计约 `77.40m USD1`，占市场总借款 Par `77.96m USD1` 的约 `99.3%`；`0x44a681...` 的 WLFI 抵押账户排第三。其余两个大额账户的抵押资产不在本次核查范围内，因此这里只能确认借款集中度，不能把它们归因于 WLFI。

另以 Ethereum JSON-RPC 在区块 `26,532,237` 对 USD1 合约执行 `balanceOf(0x003Ca23Fd5F0ca87D01F6eC6CD14A8AE60c2b97D)`，返回 `134.00298 USD1`。Dolomite 官方文档将该地址列为 Ethereum 的 DolomiteMargin 主合约。该读数是池内该时点的实际 USD1 代币余额；它不覆盖其他链，也不保证所有市场参与者能按面值立即退出。

子图和官方市场状态均显示 WLFI 借款已禁用/暂停，而 USD1 借款仍可用。这里的“WLFI 借款禁用”指不能把 WLFI 作为借出资产，并不等于现有 WLFI 抵押品不可被清算或不再承担抵押风险。

## 对基础材料的判断

基础材料把“储备钱包偿还一笔大额 USD1 借款”与“另一个地址以 WLFI 抵押借 USD1”放在一起，二者并不矛盾：旧头寸可关闭，同时另一个账户继续保有约 1,000 万美元级的 USD1 债务。当前数据也显示储备钱包仍有一笔小额开放债务。报道中的“仍持有约 1,950 万美元稳定币”属于该报道时点的钱包余额陈述，本次核查没有把它当作当前余额证据。

粗浅判断：大额偿债会降低一项近期被动抛售 ETH 的压力；但它不能单独证明 WLFI 的抛售/信心风险消失。另一地址的债务仍在，虽然快照下抵押充足、清算距离较远；USD1 借贷池的现金流动性则非常薄。就链上债务事实而言，现状更像“即时清算风险缓和，但风险敞口仍存在”，不足以单凭这项偿债得出看多结论。

## 来源与复核方法

1. [Dolomite 官方 Ethereum 子图 GraphQL 端点](https://subgraph.api.dolomite.io/api/public/1301d2d1-7a9d-4be4-9e9a-061cb8611549/subgraphs/dolomite-ethereum/latest/gn)。查询 `tokens(where:{symbol_in:["WLFI","USD1"]})`、两地址对应的 `marginAccounts`、`marginAccountTokenValues(where:{token:USD1,valuePar_lt:0},orderBy:valuePar,orderDirection:asc)`、`transaction(id:"0x0d04...53f482")` 与 `_meta`。该端点是 Dolomite 官方应用代码使用的子图端点。
2. [Dolomite 子图余额折算代码](https://github.com/dolomite-exchange/dolomite-subgraph/blob/master/src/mappings/helpers/margin-helpers.ts)：`borrowLiquidity` 与 `supplyLiquidity` 由总 Par 和利息指数调用 `parToWei` 计算；美元值再乘事件更新的 token 价格。
3. [Dolomite 风险管理文档](https://docs.dolomite.io/risk-management.md)：说明各链最低抵押率及市场 `marginPremium` 的应用方式；Ethereum 最低抵押率为 117.6470588%。文档市场状态表标注于 2026-10-13 核验，动态状态以子图快照为准。
4. [Dolomite Ethereum 主合约地址文档](https://docs.dolomite.io/smart-contract-addresses/core-immutable.md)：DolomiteMargin 为 `0x003Ca23Fd5F0ca87D01F6eC6CD14A8AE60c2b97D`。
5. [Ethereum 主网 JSON-RPC](https://ethereum.publicnode.com)：在区块 `0x194d98d`（十进制 `26,532,237`）读取 USD1 合约 `0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d` 的 `balanceOf(DolomiteMargin)`。复核调用方法：`eth_call({to: USD1, data: 0x70a08231 + leftPad(DolomiteMargin, 32)}, block)`。
6. [历史头寸关闭交易](https://etherscan.io/tx/0x0d04b0cb5c0b98603ade02daeeca88bc5b8cae97e2178a13d56b2c163453f482)；对应的转账明细来自第 1 项 Dolomite 子图的 `transaction` 实体。

### 查询限制

- 本次直接验证的是 Dolomite Ethereum 上的账户和市场，不代表地址在其他链、其他借贷平台或链下的完整负债/稳定币余额。
- 未将报道中的 5,725 ETH 卖出数量、约 936 万美元收入及 2,093 万美元还款视为已由本次查询逐笔独立复现；交易哈希、实际执行路径和报道时点需另外按新闻发布时段追查。
- 清算阈值是按当前子图价格和协议抵押率做的静态估算，不是价格预测，也不构成交易建议。
