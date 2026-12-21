MODEL INSTRUCTION: GPT-6.2 with thinking, Round 3 spec review. Answer in Traditional Chinese. Round 2 was REQUEST CHANGES, alignment 89%. Check only whether the three remaining items are now fixed in attached v3.3.2: (1) EDGAR rule/test sync + fact-version selection; (2) asOf vs evidenceCutoffAt; (3) self-contained Phase 1 contract (Minervini 8 embedded, RS count fields, aggregation truth table, fixture with expected outputs described in section 16.6). Also check the minor sync items (phaseEvaluableCompleteCount, not_applicable removal, triggeredAt/confirmedAt). Deliver per-item FIXED/PARTIALLY/NOT, new inconsistencies if any, updated verdict + alignment %, and Phase 1 start yes/no.

---
# 專業觀察與選股儀表板 — 功能規格書 FSD v3.3.2（定案版，含 GPT-6.2 覆核修訂）

- 日期：2026-12-15（v3.3.1 修訂：納入 Perplexity GPT-6.2 Sol Thinking Round 1 的 P0 修正，Round 1 alignment 85%，Round 2 89%，v3.3.2 待 Round 3 複核）
- 狀態：整合 v3.0 / v3.1 / v3.2 後的單一權威版本。與舊版衝突時，以本版為準；舊版程式碼（等分視窗 VCP、重疊杯柄視窗、252 個收市價計 RS、缺值當不合格）全部作廢，不得沿用。
- 標記：`[定案]` = 本版已決定，開發照做；`[待 Karlos 簽核]` = 已給預設值，但屬產品／策略選擇，未簽核前標示為 provisional，不得寫成已批准。

## 0. 一頁結論

1. `[定案]` Twelve Data 正式移除（須註冊及 API Key）。備援只用免憑證／免費公開介面，逐端點驗收後才算可用。
2. `[定案]` Finviz 只作美股外部連結與人工比對徽章，不是核心依賴，不假設它提供 VCP／杯柄機讀訊號；同一價格序列的兩次判讀不是獨立證據。
3. `[定案]` 富途 MCP 為四市場首選，但截至 2026-12-15，Muse 連接器目錄未有富途 MCP，接入方式未驗證。在驗證完成前，架構以「數據源介面」隔離，首個垂直切片不依賴富途。
4. `[定案]` 本地 RS 稱「Muse RS Rating」，不是官方 IBD 評級；畫面、API、文件一律如此標示。
5. `[定案]` 圖表視窗（1M–ALL）只控制可見範圍，永不改變策略計算；CAN SLIM 與 Minervini 固定用日線。
6. `[定案]` 缺資料 ≠ 不合格。所有規則三態：`pass / fail / unknown`，另有 `not_applicable`。結果分「完整通過／待補證據／不符合」三組顯示。
7. `[定案]` 首個垂直切片：美股日線 → 固定候選池 RS → Minervini 八項 → CAN SLIM 七項證據 → React 篩選與詳情。盤中、多週期觸發、視覺覆核、港股基本面、13F 全部後置。

## 1. 範圍與分期

| 期 | 內容 | 完成定義 |
|---|---|---|
| Phase 1（垂直切片） | 美股日線、固定候選池、Muse RS、Minervini、CAN SLIM 證據表（C/A 用 EDGAR、S 用通用樞紐、I 可 unknown）、React 篩選面板與詳情抽屜 | 每個判定可解釋、可回放；回歸測試全綠（§12） |
| Phase 2 | VCP／杯柄候選與突破事件、ATR／支撐阻力／趨勢線圖層、Finviz 外部連結徽章 | 形態事件有狀態機與持久化；前向紙上追蹤開始記錄 |
| Phase 3 | 港股（技術面先行，基本面 unknown 為主）、Crypto／Commodity 技術篩選、多週期確認 | 各市場逐能力驗收備援覆蓋 |
| Phase 4 | 富途 MCP 接入（驗證後）、盤中觸發、MUSE 視覺覆核、13F 機構代理、港股公告抽取 | 每項有獨立驗收；未驗證者 UI 停用並說明原因 |

`[定案]` 移出範圍：艾略特波浪（舊版只提名稱、無定義）、自動下單、持倉寫入、官方 IBD 評級宣稱、即時盤口／主力資金流的替代推算。

沿用前版但不在本版重述：四市場導覽、持倉／觀察、十大排行、市場情緒、金價卡、每日簡報。專業篩選是獨立模組，切換策略不得重算市場情緒或改變主表格報價口徑。

## 2. 候選池（Universe）— 解決缺口 1

`[定案]` RS 只在「同一市場、同一觀察日期、同一候選池」內排名，先算全池再篩選；禁止在策略通過後的子集內重排名。

| 市場 | Phase 1 候選池 | 後續 |
|---|---|---|
| US | S&P 500 成分（版本化快照，記錄生效日期） | 可加 Nasdaq 100、Russell 1000，各自獨立排名，畫面標明池名 |
| HK | —（Phase 3） | 恒生綜合指數成分或自選池，獨立排名 |
| Crypto / Commodity | —（Phase 3） | 只做技術篩選；如做 RS，池定義另行簽核 |

規則：
- `[定案]` 池成分用 point-in-time 快照；歷史回放用當日成分，處理倖存者偏差。成分變更保留版本與生效日。
- `[定案]` 排除 ETF、基金、SPAC 單位、優先股；ADR 保留但標記。同一公司多類股份（如 GOOG/GOOGL）各自排名但詳情頁互連。
- `[待 Karlos 簽核]` 流動性門檻預設：20 日平均成交額 ≥ USD 10M（US）才進 RS 排名；不達標者顯示「流動性不足，未排名」，不給評級。
- `[定案]` 上市未滿 253 個交易日：RS = `unknown（insufficient_history）`，不以較短期間外推；其餘可算的技術規則照常判定。
- `[定案]` 發布門檻：可排名標的 ≥ 100 檔且覆蓋率 ≥ 80% 才發布 RS；否則整池 RS 標 `insufficient_coverage`，Minervini 第 8 項與 CAN SLIM L 轉 `unknown`，不得用殘池重排名冒充市場排名。（舊版 `min_universe=30` 作廢。）
- `[定案]` 每次掃描回傳分母：`universeSize / priceEligible / rsEligible / fullyEvaluated` 及各規則 unknown 數。
- `[定案 v3.3.1]` RS 集合定義：`U` = 當日合資格成分證券；`T` = U 扣除已證實不達流動性門檻或上市日數不足者（流動性無法確認者留在 T、不進 R）；`R` = T 中可算出有效 RS 者。發布條件 `|R| ≥ 100 且 |R|/|T| ≥ 0.80`，另報 `|R|/|U|` 與各排除原因。百分位固定升序平均名次 `(rank−1)/(n−1)`。

## 3. 數據路由與序列口徑 — 解決缺口 3

### 3.1 路由表

| 市場 | 首選 | 免憑證備援（逐端點驗收） | 備註 |
|---|---|---|---|
| HK | 富途 MCP（未驗證） | Yahoo Finance、Stooq（EOD） | 基本面備援弱，C/A/I 預期多為 unknown |
| US | 富途 MCP（未驗證） | Yahoo Finance、Stooq；基本面 SEC EDGAR | Finviz 只作外部連結 |
| Crypto | 富途 MCP（未驗證） | Binance Public REST/WS、OKX Public REST/WS | 不同交易所同名交易對不可接續同一序列 |
| Commodity | 富途 MCP（未驗證） | Yahoo（`GC=F`、`CL=F`）、Stooq | 現貨／期貨／零售估算必須分開標示；不同月份合約不可互填 |

`[定案]` 「免 API Key」不等於即時、穩定或有再分發權。每個供應商 × 市場 × 能力（日線、盤中、EPS、機構）要有真實樣本驗收紀錄，未驗證者標「待驗證」，不計入可用備援。

### 3.2 序列級口徑（欄位級備援的補充）

- `[定案]` 一條價格序列鎖定單一來源、單一調整方式、單一幣別、單一時段定義；禁止逐根 K 線跨源填洞。換源 = 整條序列重取並記錄 `seriesProvenance {source, adjustment, currency, session, retrievedAt}`。
- `[待 Karlos 簽核]` 調整預設：拆股調整、股息不調整（貼近價格形態與 IBD 價格表現口徑）；RS、均線、52 週高低、形態樞紐共用同一調整序列。成交量用未調整原始量，拆股日以拆股因子校正歷史量以便量比可比。
- `[定案]` 只用已收市 K 線做策略判定；未收市的當日／當週／當 4H 線只供顯示並標「進行中」。
- `[定案]` 每項證據保存 `source / asOf / availableAt / basis / status`；歷史回放只用 `availableAt ≤ 掃描時間` 的版本，遲報與重列不得回填當日判定。
- `[定案]` 停牌、除權息、拆股日要有事件標記；序列有缺口時形態與均線判定降為 `insufficient_data`，不前向填補。
- `[定案 v3.3.1]` 每次掃描綁定不可變 `seriesSnapshotId`、成分快照、公司行動版本、實際生效規則版本與各輸入 `availableAt`；保留原始快照或可按雜湊取回的資料。只有事後下載的歷史資料標「事後重算」，不得標「當時可知回放」；point-in-time 回放的起始日期須經驗收後明列。

### 3.3 欄位狀態與解析器

沿用 v3.2 的 `Evidence / Field / resolve_field` 設計，狀態：`ok / fallback / stale / missing / not_applicable`，missing 附具體原因（`timeout / permission_denied / not_reported / basis_mismatch / insufficient_history`）。

補充定案：
- `[定案]` 有效期按欄位與交易日曆定義，不用全域快取 TTL。按規則仍有效的上季 EPS 不因今日斷線變 stale；昨日收市價永遠不是即時價。
- `[定案]` 時間序列與比較組（季度同比、兩期機構數）必須成組解析、成組驗證可比性後一次選用。
- `[定案]` 每來源 × 能力設獨立逾時、重試預算與短暫熔斷；相同請求併發合併。主源恢復後在下一個掃描快照切回，不在同一序列中途靜默換源。
- `[定案]` 持倉無跨券商備援：讀取失敗顯示上次成功快照並標時間，或「未能載入」；永不顯示為零持倉。


## 4. Muse RS Rating

`[定案]` 三個欄位嚴格分開：`Muse RS Rating`（橫截面排名 1–99）、`RS Line`（相對基準走勢）、`RSI`（自身動能）。RSI 永不替代 RS 門檻。

- 原始分：四段不重疊 63 交易日報酬，權重最近至最遠 `40% / 20% / 20% / 20%`；需要 **253 個收市價**（舊版 252 索引偏差已修正）。
- 映射：百分位（平均名次處理同分）→ `rating = floor(1 + 98 × pct + 0.5)`。畫面同時顯示百分位與評級，不把「評級 80」寫成精準「跑贏 80%」。
- 實作沿用 v3.2 `muse_rs()`，但發布門檻改為 §2 的 ≥100 檔且覆蓋 ≥80%。
- 例：四段回報 12%、−3%、8%、5% → 原始分 6.8%；池內 101 檔排第 81 → 百分位 80% → 評級 79。

## 5. Minervini 趨勢模板（八項）

`[定案]` 沿用 v3.2 `minervini()`：逐項三態判定，固定日線，200 日線升勢以 20 個交易日前後比較為預設（可切 100 日，屬版本化參數）。RS 預設 ≥70，≥80 為嚴格模式；用本地 RS 時結果標「以 Muse RS 計算」。適用市場：US／HK 股票；Crypto／Commodity 不啟用（與 React `allowed()` 一致，解決舊版不一致）。

## 6. CAN SLIM 風格篩選（七項）— 解決缺口 2、4

`[定案]` 按鈕與結果一律稱「CAN SLIM 風格篩選」，逐項列證據，不冒充官方 IBD 判定。適用 US／HK；Crypto／Commodity 為 `not_applicable`。實作沿用 v3.2 `can_slim()`，門檻屬 `muse.can_slim.v1` 預設，版本化。

| 字母 | 定案 |
|---|---|
| C | 同會計季度同比、同一 EPS 口徑。去年同期 EPS ≤ 0 → `unknown` 並標「基期不可比」。EDGAR 取 GAAP diluted EPS；與調整後 EPS 的差異在詳情頁明示。禁止以全年 diluted EPS 減前三季推導 Q4（稀釋加權股數不同，EPS 不可相減）；只取明確披露、同口徑單季 diluted EPS，取不到或口徑不明 = unknown。C 通過門檻明訂：同比增長 ≥ 25%。 |
| A | 最近四個完整財年、同口徑 GAAP diluted EPS：正盈利、逐年上升、三年 CAGR ≥ 25%。缺季、短財年、期間重疊或重列未決 = unknown。ROE ≥ 17% 為可選品質欄，不屬 A 必要項。 |
| N | `new_high`（收市高於此前 252 根日線最高價）OR `verified_catalyst`（有日期與可核對來源）。接近新高（距高位 ≤15%）只是觀察條件，不判 N 通過。無公告 ≠ 無催化事件。 |
| S | 見 §6.1 通用樞紐定義；成交量 ≥ 此前 50 個完整交易日均量 1.4 倍（突破日不入分母）。 |
| L | Muse RS ≥ 80（同市場同池）。行業 RS 可另列，不覆蓋市場排名。 |
| I | 同口徑兩期機構持有人數上升（Phase 4 以 13F 代理，標明非即時資金流）。Phase 1 為 unknown，因此 CAN SLIM 在 Phase 1 永遠不能「完整通過」；最高顯示「可評估項全通過；I 待補」，不得升格。固定持股 20% 不作替代。 |
| M | 明示的本地代理：基準收市 `> SMA50 > SMA200`，畫面標「本地代理，非 IBD 市場確認」。基準：US = S&P 500、HK = 恒指。 |

### 6.1 S 的通用樞紐（新定案）

舊版 S 依賴 VCP／杯柄樞紐，單獨執行 CAN SLIM 時永遠 unknown。本版定案三種模式，掃描請求以 `sMode` 指定，結果標明所用模式：

1. `pattern`（Phase 2 起）：已確認 VCP／杯柄樞紐被收市價突破。
2. `base_high`（Phase 1 唯一開放模式，UI 稱「50 日收市新高代理」，不是底部形態突破）：`H(t) = max close(t−50…t−1)`，`B(t) = close(t) > H(t)`；S pass  iff `B(t)` 真、`B(t−1)` 假、今日量比 ≥ 1.4。連續創高只有首日可 pass；首日量不足、翌日才放量不 pass。判定需至少 52 根日線。
3. `recent_breakout`：讀取已保存的突破事件，事件在有效期內（預設 5 個交易日 `[待 Karlos 簽核]`）且收市未跌回樞紐以下、未觸失效價，S 判 pass 並附事件日期。

三種模式都要求量比 ≥ 1.4（`recent_breakout` 用確認日量比，確認日為有效期第 1 日）。已知首次突破但量比不可算 → unknown；已知非首次 → fail（即使缺量）。無樞紐資料 → unknown；有樞紐但未突破 → fail。兩者必須分開（舊版 `setup is None` 合併兩者的問題在此修正：形態層回傳 `no_setup` vs `insufficient_data`）。

### 6.2 港股

`[定案]` 港股 C 原版定義下預期多為 unknown（只有半年／全年披露）。如需半年盈利版本，另設 `CAN SLIM 港股調整版` 與獨立規則 ID，不改原版定義。Phase 1 不做港股基本面。

## 7. 形態：VCP／杯柄／突破事件 — 解決缺口 5

沿用 v3.2 `patterns.py`（已確認轉折點、Wilder ATR、樞紐確認時間防回填），補以下定案：

- `[定案]` 前置條件：形態候選必須同時滿足 Minervini 第 1、5、6 項（價在 150/200MA 之上、50MA 之上、高於 52 週低 30%）才標「有效候選」；否則只標「結構相似，未處上升趨勢」，不進突破監察。`[待 Karlos 簽核]` 是否放寬。
- `[定案]` 距樞紐距離：候選顯示 `distanceToPivot %`；收市已高於樞紐 5% 以上標「已延伸」，不重發突破事件。
- `[定案]` 事件狀態機：`candidate → confirmed（放量突破）/ weak_breakout（突破但量不足）→ expired / invalidated（跌破失效價）`。`weak_breakout` 在其後 3 個交易日內任一日量比 ≥1.4 且收市守樞紐之上，可升級 confirmed；逾期 expired。解決舊版「弱量突破翌日永遠唔再確認」。
- `[定案]` 事件以 `instrumentId + timeframe + setupId + triggeredAt` 持久化；歷史回放逐根推進，不用今日合併轉折表推斷當時已知形態。
- `[定案]` 參數（收縮深度、杯深、柄深、量縮門檻等）全部版本化（`muse.patterns.v1`），結果附參數版本。
- `[定案]` 驗證：Phase 2 起所有 confirmed 事件進前向紙上追蹤（記錄 5/10/20 日後表現與失效），累積樣本前不宣稱偵測器有效；不做以同一數據調參的回測宣稱。

ATR／趨勢線／支撐阻力沿用 v3.2 `chart_levels()`（0.5×ATR 聚類容差、三點擬合），定位為價格結構圖層，不是買賣訊號。

## 8. 多週期確認（MTF，Phase 3）

`[定案]` 兩種模式分開，不共用徽章：
- `MTF 突破確認`：1W 趨勢（完成週線收市 > SMA30W 且 SMA30W 高於四週前）→ 1D 形態有效且有樞紐 → 1H/4H 已收市線首次越樞紐。無樞紐時第三級 `not_applicable`，不宣稱突破確認。
- `MTF 趨勢一致`：三級趨勢方向一致（純趨勢策略用）。

顯示「2 項通過／1 項缺資料」，不只顯示 `2/3`。港股 4H 時段對齊未驗證前預設 1H，由使用者明確改選，不靜默替代；跨午休拼接規則須先定義。每級 `closedAt ≤ asOf`。

## 9. API 契約

沿用 v3.1 §8 四個介面，補充：
- `POST /api/screens` 輸入加 `sMode`、`ruleVersions`（可選，預設最新）；回傳加 `universeSize / priceEligible / rsEligible / fullyEvaluated`、各規則 unknown 數、`seriesProvenance` 摘要。
- 組合三態：`ALL` 一 fail 即 fail、全 pass 才 pass；`ANY` 一 pass 即 pass、全 fail 才 fail；其餘 unknown。`minRs = null` = 用策略預設，不是關閉 RS 規則。
- 大型掃描回 `202` + 工作 ID；前端切換市場／發新請求時取消舊查詢，晚到舊回應不得覆蓋當前畫面。
- `POST /api/visual-reviews` 後端按分析快照生成圖與數值，不接受客戶端任意外部圖片 URL；不傳持倉成本、帳戶資料、私人備註。

## 10. React 篩選面板

沿用 v3.1 §9 可控面板（草稿 vs 執行分離、`key={market}` 重建草稿），修正：
- `[定案 v3.3.1]` 快捷預設只填入草稿並顯示與現草稿的差異，使用者按「套用」才執行；畫面與請求共用同一套參數。（GPT-6.2 Round 1 REJECT 即時執行；仍待 Karlos 簽核確認。）
- `[定案]` 預設 `triggerTf` 必須在 `enabledTimeframes` 內，否則 MTF 選項停用並說明，不送出無效請求。
- 視覺語系沿用 `#FAF8F4` 暖白底、`#8C6A1F` 金色；結果三組分開：「完整通過／待補證據（列缺項）／不符合」。
- Finviz 徽章（US，Phase 2）：外部連結 + 人工比對狀態（未比對／一致／不一致），不自動抓取。

## 11. MUSE 視覺覆核（Phase 4）

沿用 v3.1 §10 輸出契約（zod schema、`anchorId` 驗證、不用自報信心作門檻、不同意見並列不覆蓋規則）。補充：`[定案]` 未證實部署環境可呼叫視覺模型前，功能停用並在 UI 說明；已保存快照可覆核並標「歷史快照」；形態區間長於顯示視窗時後端補齊並標覆核範圍。

## 12. 回歸測試與驗收（Phase 1 必過）

沿用 v3.1 測試表，另加：
| 測試 | 預期 |
|---|---|
| RS 池 99 檔或覆蓋 79% | 不發布 RS；L 與 Minervini 第 8 項 unknown |
| S `base_high`：今日首次突破 50 日高 + 量比 1.5 | S pass，附樞紐與量比證據 |
| S 無樞紐資料 vs 有樞紐未突破 | 分別 unknown / fail，不合併 |
| 弱量突破後第 2 日放量守樞紐 | 事件升級 confirmed（Phase 2） |
| 換備援源 | 整條序列重取，provenance 更新；不出現跨源拼接 |
| EDGAR EPS 取版 | 有可比單季披露 → 採用；只有全年+前三季 → unknown；截點前後各一版重列 → 用截點前版本 |
| 富途全斷、備援只有日線 | 技術篩選繼續；C/A/I 待補；盤中停用；持倉不歸零 |
| `1Y` 切 `1M` | 策略結果、SMA200、RS 不變 |

斷線驗收沿用 v3.2 §14 五項，Phase 1 至少通過第 1、2、5 項的美股部分。

## 13. 待 Karlos 簽核清單（已給預設，不阻塞 Phase 1 開發）

1. 流動性門檻 USD 10M（§2）
2. 價格調整：拆股調整、股息不調整（§3.2）
3. `recent_breakout` 有效期 5 個交易日（§6.1）
4. 形態前置趨勢條件是否放寬（§7）
5. 快捷預設 UX 二選一（§10）
6. Phase 1 候選池 S&P 500 是否合意，或改 Nasdaq 100／Russell 1000（§2）

## 14. 下一步

Phase 1 垂直切片開工前只需確認 §13 第 6 項（候選池），其餘用預設值並標 provisional。富途 MCP 接入驗證可並行進行，不阻塞切片。

## 15. Phase 1 判定契約（v3.3.1 新增，自包含）

- 掃描截止：美股收市後、供應商日線定版後執行；`asOf` = 掃描交易日收市。收市後發布的財報以 `availableAt` 決定納入哪次掃描，不回填。
- 證券識別：`instrumentId` 為主鍵，ticker 與 CIK 為帶生效日期的映射；換 ticker 不換 instrumentId。
- M 基準序列：S&P 500 指數日線，來源與可用時間隨掃描快照記錄；基準缺數時 M = unknown。
- N：未創新高且催化資料源未驗收時 N = unknown，不是 fail。
- 狀態映射：`no_setup`（有足夠資料、無形態）→ 該形態規則 fail；`insufficient_data` → unknown；`not_applicable` 不計入分母。ALL/ANY 真值表：ALL 一 fail 即 fail、全 pass 才 pass、其餘 unknown；ANY 一 pass 即 pass、全 fail 才 fail、其餘 unknown。
- `fullyEvaluated` = 七項（或八項）全部非 unknown 的標的數，分母為 U。
- 固定測試資料：Phase 1 驗收附端到端 fixture（成分快照 → 日線 → RS → 規則 → React 分組），涵蓋拆股、停牌、缺根、換 ticker、成分進出、EDGAR 重列、連續創高、等於樞紐、資料缺口。
- §13 預設更新（Round 1 後，仍待 Karlos 簽核）：1 流動性 = 最近 20 個完整交易日原始收市×原始量平均，有效日不足 = unknown 不剔除；3 recent_breakout 確認日為第 1 日、5 日有效、用確認日量比、Phase 1 不開放；5 預設填草稿（見 §10）；6 S&P 500（GPT-6.2 AFFIRM）。

## 16. v3.3.2 補充契約（Round 2 P0 收尾，覆蓋舊條文衝突處）

### 16.1 時間與證據截止
- `asOf` = 交易日收市（行情觀察日）；`evidenceCutoffAt` = 掃描實際執行時刻；另存 `executedAt`。
- 財報納入規則：`availableAt ≤ evidenceCutoffAt` 才納入該次掃描（即晚上 6 時掃描納入下午 4:10 發布的財報）；回放用保存的 `evidenceCutoffAt` 選同一版本。§3.2 的「掃描時間」一律指 `evidenceCutoffAt`。

### 16.2 EDGAR 事實取版
- 同一會計期多筆事實：取 `availableAt ≤ evidenceCutoffAt` 中最新一版（重列優先於原報，前提是重列在截止前發布）；口徑（diluted、單季、幣別）必須一致，否則 unknown。
- C 配對：最新單季與去年同會計季（fiscal period 對齊，非日曆季）；A：四個完整財年同口徑。

### 16.3 Minervini 八項（內嵌，Phase 1 規範性）
1. 價 > 150MA 且 > 200MA；2. 150MA > 200MA；3. 200MA 高於 20 交易日前；4. 50MA > 150MA 且 > 200MA；5. 價 > 50MA；6. 價 ≥ 52 週低 ×1.30；7. 價 ≥ 52 週高 ×0.75；8. Muse RS ≥ 70（嚴格模式 80）。資料不足 252 根或含缺口 → 相關項 unknown。

### 16.4 API 計數與聚合
- `universeSize=|U|`、`rsCoverageDenominator=|T|`、`rsEligible=|R|`；`priceEligible` 廢棄，前端不得反推覆蓋率。
- 聚合前先移除 `not_applicable`；移除後零項 → `not_applicable`；`unknown` 不移除。
- 另回 `phaseEvaluableCompleteCount`（Phase 1 CAN SLIM 以六個啟用項計）；「可評估項全通過；I 待補」只在六項全 pass 時顯示，否則逐項列缺項（如 C、I）。

### 16.5 突破事件欄位同步（Phase 2 前置定義）
- 事件分開記錄 `triggeredAt`（首次越樞紐）、`confirmedAt`（量比達標日）、兩日量比、凍結樞紐與失效價；`recent_breakout` 以 `confirmedAt` 計時、用確認日量比。§6.1/§7/§15 以本節為準。

### 16.6 Fixture
- 端到端 fixture 與預期輸出：`fixtures/phase1_fixture.json`（同目錄），涵蓋 RS 排名、base_high 連續創高、缺量 unknown、EDGAR 取版、CAN SLIM 分組。實作驗收以 fixture 全綠為準。
