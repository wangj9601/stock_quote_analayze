<template>
  <div class="cupb-management">
    <div class="page-header">
      <h1 class="page-title">杯底形态策略（CUPB）管理</h1>
      <p class="page-subtitle">参数版本 · 按行业/概念/个股试算与预计算 · 信号结果</p>
    </div>

    <el-tabs v-model="activeTab">
      <el-tab-pane label="策略配置" name="config">
        <div class="toolbar">
          <el-button type="primary" @click="loadConfigs">刷新</el-button>
          <el-button @click="showCreate = true">新建版本</el-button>
        </div>
        <el-table :data="configs" stripe v-loading="loadingConfigs">
          <el-table-column prop="id" label="ID" width="70" />
          <el-table-column prop="name" label="名称" width="160" />
          <el-table-column prop="description" label="说明" />
          <el-table-column label="默认" width="80">
            <template #default="{ row }">
              <el-tag v-if="row.is_default" type="success">是</el-tag>
              <el-button v-else link type="primary" @click="onSetDefault(row.id)">设为默认</el-button>
            </template>
          </el-table-column>
          <el-table-column label="启用" width="80">
            <template #default="{ row }">
              <el-tag :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? '是' : '否' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEdit(row)">编辑 JSON</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="分析试算 / 预计算" name="analyze">
        <el-form label-width="110px" class="scope-form">
          <el-form-item label="基准日">
            <el-date-picker
              v-model="scopeForm.trade_date"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="留空=最新交易日"
              style="width: 220px"
            />
          </el-form-item>
          <el-form-item label="配置版本">
            <el-select v-model="scopeForm.config_id" clearable placeholder="默认配置" style="width: 280px">
              <el-option
                v-for="c in configs"
                :key="c.id"
                :label="`${c.name} (#${c.id})${c.is_default ? ' · 默认' : ''}`"
                :value="c.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="状态过滤">
            <el-select v-model="scopeForm.status_filter" style="width: 220px">
              <el-option label="全部（forming+confirmed）" value="both" />
              <el-option label="仅形成中 forming" value="forming" />
              <el-option label="仅已确认 confirmed" value="confirmed" />
            </el-select>
          </el-form-item>
          <el-form-item label="价格口径">
            <el-switch
              v-model="scopeForm.use_qfq"
              active-text="前复权"
              inactive-text="不复权"
            />
            <span class="hint">前复权与形态识别工具默认口径一致；与不复权结果分别缓存</span>
          </el-form-item>
          <el-form-item label="股票池">
            <el-select v-model="scopeForm.stock_pool_mode" style="width: 220px" @change="onPoolModeChange">
              <el-option label="行业板块" value="industry_board" />
              <el-option label="概念板块" value="concept_board" />
              <el-option label="个股" value="stocks" />
              <el-option label="全市场" value="market" />
            </el-select>
          </el-form-item>

          <el-form-item v-if="scopeForm.stock_pool_mode === 'industry_board'" label="行业板块" required>
            <BoardPickerDialog v-model="selectedIndustryBoardCodes" board-type="industry" />
          </el-form-item>

          <el-form-item v-if="scopeForm.stock_pool_mode === 'concept_board'" label="概念板块" required>
            <BoardPickerDialog v-model="selectedConceptBoardCodes" board-type="concept" />
          </el-form-item>

          <el-form-item v-if="scopeForm.stock_pool_mode === 'stocks'" label="个股代码" required>
            <el-input
              v-model="stockCodesText"
              type="textarea"
              :rows="3"
              placeholder="多个代码用逗号、空格或换行分隔，如 600519,000001"
            />
          </el-form-item>

          <el-form-item
            v-if="showCnBoardSegments"
            label="A股板块"
          >
            <el-checkbox-group v-model="selectedCnBoardSegments" class="cn-board-group">
              <el-checkbox label="MAIN">主板</el-checkbox>
              <el-checkbox label="CYB">创业板</el-checkbox>
              <el-checkbox label="SZ_SME">中小板</el-checkbox>
              <el-checkbox label="KCB">科创板</el-checkbox>
              <el-checkbox label="BJ">北证</el-checkbox>
            </el-checkbox-group>
            <div class="hint block-hint">可多选；不选时默认沪深主板/创业/科创/中小板，自动排除 4/8 打头无效代码及北证</div>
          </el-form-item>

          <el-form-item v-if="scopeForm.stock_pool_mode === 'market'" label="市场范围">
            <el-checkbox-group v-model="selectedMarketScopes">
              <el-checkbox label="CN">A股</el-checkbox>
              <el-checkbox label="HK">港股</el-checkbox>
            </el-checkbox-group>
          </el-form-item>

          <el-form-item v-if="scopeForm.stock_pool_mode === 'market'" label="提示">
            <span class="hint">全市场扫描较慢，建议先用板块/个股试算；A股默认过滤 4/8 打头无效代码</span>
          </el-form-item>

          <el-form-item>
            <el-button type="primary" :loading="trialing" @click="onTrial">试算（利旧入库）</el-button>
            <el-button type="danger" :loading="forcing" @click="onForce">强制计算</el-button>
            <el-button type="warning" :loading="precomputing" @click="onPrecompute">写入预计算</el-button>
            <span class="hint">试算优先复用已入库信号；强制计算忽略缓存并全量重算入库</span>
          </el-form-item>
        </el-form>

        <div v-if="trialMeta" class="meta-line">
          日期 {{ trialMeta.trade_date }} · 扫描 {{ trialMeta.screened }} · 命中 {{ trialMeta.hit_count }}
          <span v-if="trialMeta.reused != null"> · 利旧 {{ trialMeta.reused }}</span>
          <span v-if="trialMeta.computed != null"> · 新算 {{ trialMeta.computed }}</span>
          <span v-if="trialMeta.saved != null"> · 入库 {{ trialMeta.saved }}</span>
          <span v-if="trialMeta.force"> · 强制</span>
          <span v-if="trialMeta.price_adjust"> · {{ trialMeta.price_adjust === 'qfq' ? '前复权' : '不复权' }}</span>
          <span v-if="trialMeta.scope_meta"> · 模式 {{ trialMeta.scope_meta.stock_pool_mode }}</span>
          <span> · 列表为摘要，点「明细」看完整字段</span>
        </div>
        <CupbGradeVolumeRulesPanel />
        <div class="cupb-table-wrap">
          <el-table
            class="cupb-table"
            :data="trialItems"
            stripe
            border
            v-loading="trialing"
            max-height="480"
            style="width: 100%"
            table-layout="fixed"
          >
            <el-table-column prop="code" label="代码" width="88" />
            <el-table-column prop="name" label="名称" min-width="100" show-overflow-tooltip />
            <el-table-column prop="status" label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="row.status === 'confirmed' ? 'success' : 'warning'" size="small">
                  {{ statusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="grade" width="72" align="center">
              <template #header>
                <span class="col-header">
                  等级
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">A：量价≥3 且非延长/深杯受限<br />B：量价 1～2<br />C：延长/深杯或量价 0<br />详见上方判定规则</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <el-tag v-if="row.grade" :type="gradeTagType(row.grade)" size="small">{{ row.grade }}</el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column prop="volume_score" width="72" align="center">
              <template #header>
                <span class="col-header">
                  量价
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">0～4：四项量价检查通过数<br />完整明细见右侧抽屉</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                {{ formatVolumeScore(row.volume_score) }}
              </template>
            </el-table-column>
            <el-table-column prop="board_labels" label="所属板块" min-width="100" show-overflow-tooltip />
            <el-table-column prop="last_close" label="收盘" width="80" align="right" />
            <el-table-column prop="cup_depth_pct" label="杯深%" width="80" align="right" />
            <el-table-column prop="dist_to_rim_pct" width="128" align="right">
              <template #header>
                <span class="col-header">
                  偏离杯口
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">收盘相对杯口偏离百分比<br />买点内：已确认且偏离 ≤ 5%<br />已远离：已确认且偏离 &gt; 5%</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <div class="pivot-cell">
                  <span>{{ formatDistToRim(row) }}</span>
                  <el-tag
                    v-if="pivotTagInfo(row)"
                    :type="pivotTagInfo(row)!.type"
                    size="small"
                  >
                    {{ pivotTagInfo(row)!.label }}
                  </el-tag>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="confirm_date" label="确认日" width="112" />
            <el-table-column label="操作" width="80" fixed="right" align="center">
              <template #default="{ row }">
                <el-button link type="primary" @click="openSignalDetail(row)">明细</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div class="toolbar" style="margin-top: 8px">
          <el-button :disabled="!trialItems.length" @click="exportTrialCsv">导出试算表</el-button>
        </div>
      </el-tab-pane>

      <el-tab-pane label="信号结果" name="signals">
        <div class="toolbar">
          <el-date-picker
            v-model="signalRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日"
            end-placeholder="结束日"
            range-separator="至"
          />
          <el-select v-model="signalQuery.config_id" clearable placeholder="配置" style="width: 200px">
            <el-option
              v-for="c in configs"
              :key="c.id"
              :label="`${c.name} (#${c.id})`"
              :value="c.id"
            />
          </el-select>
          <el-select v-model="signalQuery.status" clearable placeholder="状态" style="width: 140px">
            <el-option label="forming" value="forming" />
            <el-option label="confirmed" value="confirmed" />
          </el-select>
          <el-input v-model="signalQuery.code" clearable placeholder="代码" style="width: 120px" />
          <el-button type="primary" :loading="loadingSignals" @click="loadSignals">查询</el-button>
          <el-button @click="openStockHistory()">个股历史</el-button>
          <el-button :disabled="!signalItems.length" @click="exportSignalsCsv">导出信号表</el-button>
        </div>
        <div class="meta-line">
          共 {{ signalTotal }} 条
          <template v-if="signalItems.length && signalItems.length < signalTotal">，当前展示前 {{ signalItems.length }} 条</template>
          · 同一天查当日，跨天查已入库历史 · 点「明细」查看完整字段
        </div>
        <CupbGradeVolumeRulesPanel />
        <div class="cupb-table-wrap">
          <el-table
            class="cupb-table"
            :data="signalItems"
            stripe
            border
            v-loading="loadingSignals"
            max-height="520"
            style="width: 100%"
            table-layout="fixed"
          >
            <el-table-column prop="date" label="信号日" width="112" />
            <el-table-column prop="code" label="代码" width="88" />
            <el-table-column prop="name" label="名称" min-width="100" show-overflow-tooltip />
            <el-table-column prop="status" label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="row.status === 'confirmed' ? 'success' : 'warning'" size="small">
                  {{ statusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="grade" width="72" align="center">
              <template #header>
                <span class="col-header">
                  等级
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">A：量价≥3 且非延长/深杯受限<br />B：量价 1～2<br />C：延长/深杯或量价 0<br />详见上方判定规则</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <el-tag v-if="row.grade" :type="gradeTagType(row.grade)" size="small">{{ row.grade }}</el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column prop="volume_score" width="72" align="center">
              <template #header>
                <span class="col-header">
                  量价
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">0～4：四项量价检查通过数<br />完整明细见右侧抽屉</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                {{ formatVolumeScore(row.volume_score) }}
              </template>
            </el-table-column>
            <el-table-column prop="board_labels" label="所属板块" min-width="100" show-overflow-tooltip />
            <el-table-column prop="last_close" label="收盘" width="80" align="right" />
            <el-table-column prop="cup_depth_pct" label="杯深%" width="80" align="right" />
            <el-table-column prop="dist_to_rim_pct" width="128" align="right">
              <template #header>
                <span class="col-header">
                  偏离杯口
                  <el-tooltip placement="top" effect="light" :show-after="200">
                    <template #content>
                      <div class="col-tip">收盘相对杯口偏离百分比<br />买点内：已确认且偏离 ≤ 5%<br />已远离：已确认且偏离 &gt; 5%</div>
                    </template>
                    <el-icon class="col-help"><QuestionFilled /></el-icon>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <div class="pivot-cell">
                  <span>{{ formatDistToRim(row) }}</span>
                  <el-tag
                    v-if="pivotTagInfo(row)"
                    :type="pivotTagInfo(row)!.type"
                    size="small"
                  >
                    {{ pivotTagInfo(row)!.label }}
                  </el-tag>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="confirm_date" label="确认日" width="112" />
            <el-table-column label="操作" width="120" fixed="right" align="center">
              <template #default="{ row }">
                <el-button link type="primary" @click="openSignalDetail(row)">明细</el-button>
                <el-button link type="primary" @click="openStockHistory(row)">历史</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="stockHistoryVisible" :title="stockHistoryTitle" width="920px">
      <div class="toolbar">
        <el-input v-model="stockHistoryForm.code" placeholder="股票代码" style="width: 140px" maxlength="6" />
        <el-date-picker
          v-model="stockHistoryForm.range"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日"
          end-placeholder="结束日"
          range-separator="至"
        />
        <el-button type="primary" :loading="loadingStockHistory" @click="loadStockHistory">查询</el-button>
      </div>
      <div class="meta-line">
        {{ stockHistoryName }}共 {{ stockHistoryTotal }} 条
        <template v-if="stockHistorySpan"> · {{ stockHistorySpan }}</template>
        · 只读已入库信号，未填日期时查询该股全部历史
      </div>
      <el-table :data="stockHistoryItems" stripe border v-loading="loadingStockHistory" max-height="420">
        <el-table-column prop="date" label="信号日" width="112" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.status === 'confirmed' ? 'success' : 'warning'" size="small">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="grade" label="等级" width="72" align="center" />
        <el-table-column prop="volume_score" label="量价" width="72" align="center" />
        <el-table-column prop="last_close" label="收盘" width="88" align="right" />
        <el-table-column prop="rim" label="杯口" width="88" align="right" />
        <el-table-column prop="cup_depth_pct" label="杯深%" width="88" align="right" />
        <el-table-column prop="confirm_date" label="确认日" width="112" />
        <el-table-column label="操作" width="80" align="center">
          <template #default="{ row }">
            <el-button link type="primary" @click="openSignalDetail(row)">明细</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-drawer
      v-model="detailVisible"
      :title="detailTitle"
      size="440px"
      direction="rtl"
      destroy-on-close
    >
      <template v-if="detailRow">
        <h4 class="detail-section-title">基本信息</h4>
        <el-descriptions :column="1" border size="small" class="detail-desc">
          <el-descriptions-item label="信号日">{{ detailRow.date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="代码">{{ detailRow.code || '—' }}</el-descriptions-item>
          <el-descriptions-item label="名称">{{ detailRow.name || '—' }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="detailRow.status === 'confirmed' ? 'success' : 'warning'" size="small">
              {{ statusLabel(detailRow.status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="曾确认">
            {{ detailRow.ever_confirmed ? '是' : '否' }}
          </el-descriptions-item>
          <el-descriptions-item label="历史确认日">{{ detailRow.first_confirm_date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="等级">
            <el-tag v-if="detailRow.grade" :type="gradeTagType(detailRow.grade)" size="small">{{ detailRow.grade }}</el-tag>
            <span v-else>—</span>
          </el-descriptions-item>
          <el-descriptions-item label="量价得分">{{ formatVolumeScore(detailRow.volume_score) }}</el-descriptions-item>
          <el-descriptions-item label="所属板块">{{ formatBoardLabels(detailRow.board_labels) }}</el-descriptions-item>
          <el-descriptions-item label="复权方式">{{ priceAdjustLabel(detailRow.price_adjust) }}</el-descriptions-item>
        </el-descriptions>

        <h4 class="detail-section-title">量价检查</h4>
        <el-descriptions :column="1" border size="small" class="detail-desc">
          <el-descriptions-item
            v-for="item in volumeFlagRows(detailRow)"
            :key="item.key"
            :label="item.label"
          >
            <el-tag :type="item.ok ? 'success' : 'info'" size="small">{{ item.ok ? '通过' : '未过' }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item v-if="!volumeFlagRows(detailRow).length" label="—">暂无量价明细</el-descriptions-item>
        </el-descriptions>

        <h4 class="detail-section-title">形态价位</h4>
        <el-descriptions :column="1" border size="small" class="detail-desc">
          <el-descriptions-item label="收盘">{{ fmtNum(detailRow.last_close) }}</el-descriptions-item>
          <el-descriptions-item label="左沿">{{ fmtNum(detailRow.left_rim_price) }}</el-descriptions-item>
          <el-descriptions-item label="杯底">{{ fmtNum(detailRow.cup_bottom_price) }}</el-descriptions-item>
          <el-descriptions-item label="右沿">{{ fmtNum(detailRow.right_rim_price) }}</el-descriptions-item>
          <el-descriptions-item label="柄低">{{ fmtNum(detailRow.handle_low_price) }}</el-descriptions-item>
          <el-descriptions-item label="杯口">{{ fmtNum(detailRow.rim) }}</el-descriptions-item>
          <el-descriptions-item label="杯深%">{{ fmtNum(detailRow.cup_depth_pct) }}</el-descriptions-item>
          <el-descriptions-item label="柄回撤%">{{ fmtNum(detailRow.handle_retrace_pct) }}</el-descriptions-item>
          <el-descriptions-item label="偏离杯口%">{{ formatDistToRim(detailRow) }}</el-descriptions-item>
          <el-descriptions-item label="买点状态">
            <el-tag
              v-if="pivotTagInfo(detailRow)"
              :type="pivotTagInfo(detailRow)!.type"
              size="small"
            >
              {{ pivotTagInfo(detailRow)!.label }}
            </el-tag>
            <span v-else>—</span>
          </el-descriptions-item>
        </el-descriptions>

        <h4 class="detail-section-title">关键日期</h4>
        <el-descriptions :column="1" border size="small" class="detail-desc">
          <el-descriptions-item label="左沿日">{{ detailRow.left_rim_date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="杯底日">{{ detailRow.cup_bottom_date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="右沿日">{{ detailRow.right_rim_date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="柄低日">{{ detailRow.handle_low_date || '—' }}</el-descriptions-item>
          <el-descriptions-item label="确认日">{{ detailRow.confirm_date || '—' }}</el-descriptions-item>
        </el-descriptions>

        <h4 v-if="qualityFlagText(detailRow)" class="detail-section-title">质量标记</h4>
        <p v-if="qualityFlagText(detailRow)" class="detail-quality">{{ qualityFlagText(detailRow) }}</p>
      </template>
    </el-drawer>

    <el-dialog v-model="showCreate" title="新建配置版本" width="640px">
      <el-form label-width="100px">
        <el-form-item label="名称"><el-input v-model="createForm.name" /></el-form-item>
        <el-form-item label="说明"><el-input v-model="createForm.description" /></el-form-item>
        <el-form-item label="设为默认"><el-switch v-model="createForm.set_default" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreate = false">取消</el-button>
        <el-button type="primary" @click="onCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showEdit" title="编辑 config_params" width="720px">
      <el-input v-model="editJson" type="textarea" :rows="18" />
      <template #footer>
        <el-button @click="showEdit = false">取消</el-button>
        <el-button type="primary" @click="onSaveEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmStrategyJob } from '@/utils/confirmDanger'
import { QuestionFilled } from '@element-plus/icons-vue'
import * as XLSX from 'xlsx'
import cupbApi, { type CupbScopeBody } from '@/services/cupbApi'
import BoardPickerDialog from '@/components/common/BoardPickerDialog.vue'
import CupbGradeVolumeRulesPanel from '@/components/cupb/CupbGradeVolumeRulesPanel.vue'

const VOLUME_FLAG_LABELS: Record<string, string> = {
  bottom_shrink: '杯底缩量',
  right_expand: '右侧放量',
  handle_shrink: '柄部缩量',
  breakout_expand: '突破放量',
}

function gradeTagType(grade: string): 'success' | 'primary' | 'warning' | 'info' | 'danger' {
  const g = String(grade || '').toUpperCase()
  if (g === 'A') return 'success'
  if (g === 'B') return 'primary'
  if (g === 'C') return 'warning'
  return 'info'
}

function statusLabel(status: unknown): string {
  const s = String(status || '')
  if (s === 'confirmed') return '已确认'
  if (s === 'forming') return '形成中'
  return s || '—'
}

function formatVolumeScore(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  return String(v)
}

function fmtNum(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  return String(v)
}

function getDistToRim(row: any): number | null {
  const raw = row?.dist_to_rim_pct ?? row?.detail?.dist_to_rim_pct
  if (raw === null || raw === undefined || raw === '') return null
  const n = Number(raw)
  return Number.isFinite(n) ? n : null
}

function getExtendedPivot(row: any): boolean | null {
  const raw = row?.extended_pivot ?? row?.detail?.extended_pivot
  if (raw === true || raw === 'true') return true
  if (raw === false || raw === 'false') return false
  return null
}

function formatDistToRim(row: any): string {
  const v = getDistToRim(row)
  if (v === null) return '—'
  const sign = v > 0 ? '+' : ''
  return `${sign}${v.toFixed(2)}%`
}

function pivotTagInfo(row: any): { label: string; type: 'success' | 'danger' } | null {
  if (row?.status !== 'confirmed') return null
  const ext = getExtendedPivot(row)
  if (ext === true) return { label: '已远离', type: 'danger' }
  if (ext === false) return { label: '买点内', type: 'success' }
  return null
}

function formatBoardLabels(raw: unknown): string {
  if (raw == null || raw === '') return '—'
  if (Array.isArray(raw)) return raw.map((x) => String(x)).filter(Boolean).join('、') || '—'
  return String(raw)
}

function priceAdjustLabel(raw: unknown): string {
  const p = String(raw || '')
  if (p === 'qfq') return '前复权'
  if (p === 'none' || p === 'raw') return '不复权'
  return p || '—'
}

function volumeFlagRows(row: any): { key: string; label: string; ok: boolean }[] {
  const flags = row?.detail?.volume_flags ?? row?.volume_flags
  if (!flags || typeof flags !== 'object') return []
  return Object.entries(VOLUME_FLAG_LABELS).map(([key, label]) => ({
    key,
    label,
    ok: Boolean(flags[key]),
  }))
}

function qualityFlagText(row: any): string {
  const qf = row?.detail?.quality_flags ?? row?.quality_flags
  if (!qf) return ''
  if (Array.isArray(qf)) return qf.map((x) => String(x)).filter(Boolean).join('、')
  if (typeof qf === 'object') {
    return Object.entries(qf)
      .filter(([, v]) => Boolean(v))
      .map(([k]) => String(k))
      .join('、')
  }
  return String(qf)
}

const detailVisible = ref(false)
const detailRow = ref<any>(null)
const detailTitle = computed(() => {
  const r = detailRow.value
  if (!r) return '信号明细'
  return `信号明细 · ${r.code || ''} ${r.name || ''}`.trim()
})

function openSignalDetail(row: any) {
  detailRow.value = row
  detailVisible.value = true
}

const activeTab = ref('config')
const configs = ref<any[]>([])
const loadingConfigs = ref(false)
const showCreate = ref(false)
const showEdit = ref(false)
const editId = ref<number | null>(null)
const editJson = ref('')
const createForm = reactive({ name: '', description: '', set_default: false })

const scopeForm = reactive({
  trade_date: '',
  config_id: undefined as number | undefined,
  status_filter: 'both',
  use_qfq: false,
  stock_pool_mode: 'stocks' as CupbScopeBody['stock_pool_mode'],
})
const stockCodesText = ref('')
const selectedIndustryBoardCodes = ref<string[]>([])
const selectedConceptBoardCodes = ref<string[]>([])
const selectedMarketScopes = ref<Array<'CN' | 'HK'>>(['CN'])
const selectedCnBoardSegments = ref<string[]>([])

const showCnBoardSegments = computed(() => {
  const mode = scopeForm.stock_pool_mode
  if (mode === 'market') return selectedMarketScopes.value.includes('CN')
  return mode === 'industry_board' || mode === 'concept_board' || mode === 'stocks'
})

const trialing = ref(false)
const forcing = ref(false)
const precomputing = ref(false)
const trialItems = ref<any[]>([])
const trialMeta = ref<any>(null)

const today = new Date().toISOString().slice(0, 10)
const signalRange = ref<[string, string]>([today, today])
const signalQuery = reactive({
  config_id: undefined as number | undefined,
  status: '' as string,
  code: '',
})
const signalItems = ref<any[]>([])
const signalTotal = ref(0)
const loadingSignals = ref(false)
const stockHistoryVisible = ref(false)
const loadingStockHistory = ref(false)
const stockHistoryItems = ref<any[]>([])
const stockHistoryTotal = ref(0)
const stockHistoryName = ref('')
const stockHistorySpan = ref('')
const stockHistoryForm = reactive({
  code: '',
  range: null as [string, string] | null,
})
const stockHistoryTitle = computed(() => `${stockHistoryForm.code || '个股'} 杯底历史`)

function openStockHistory(row?: any) {
  const code = String(row?.code || signalQuery.code || '').trim()
  stockHistoryForm.code = code
  stockHistoryForm.range = null
  stockHistoryVisible.value = true
  if (code) void loadStockHistory()
}

async function loadStockHistory() {
  const code = stockHistoryForm.code.trim()
  if (!code) {
    ElMessage.warning('请填写股票代码')
    return
  }
  loadingStockHistory.value = true
  try {
    const range = stockHistoryForm.range
    const data = await cupbApi.stockHistory({
      code,
      start_date: range?.[0],
      end_date: range?.[1],
      config_id: signalQuery.config_id,
    })
    stockHistoryItems.value = data.items || []
    stockHistoryTotal.value = data.total ?? stockHistoryItems.value.length
    stockHistoryName.value = data.name ? `${data.name} · ` : ''
    stockHistorySpan.value = data.start_date && data.end_date ? `${data.start_date} 至 ${data.end_date}` : ''
    if (data.start_date && data.end_date) {
      stockHistoryForm.range = [data.start_date, data.end_date]
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '个股历史查询失败')
  } finally {
    loadingStockHistory.value = false
  }
}

function parseStockCodes(text: string): string[] {
  return text
    .split(/[\s,，;；\n]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

const GRADE_RANK: Record<string, number> = { A: 0, B: 1, C: 2, X: 3 }

function sortByConfirmDateDesc(rows: any[]): any[] {
  return [...rows].sort((a, b) => {
    const ta = String(a?.date || '')
    const tb = String(b?.date || '')
    if (ta !== tb) return tb.localeCompare(ta)
    const sa = a?.status === 'confirmed' ? 0 : 1
    const sb = b?.status === 'confirmed' ? 0 : 1
    if (sa !== sb) return sa - sb
    const ea = getExtendedPivot(a) === true ? 1 : 0
    const eb = getExtendedPivot(b) === true ? 1 : 0
    if (ea !== eb) return ea - eb
    const ga = GRADE_RANK[String(a?.grade || '').toUpperCase()] ?? 4
    const gb = GRADE_RANK[String(b?.grade || '').toUpperCase()] ?? 4
    if (ga !== gb) return ga - gb
    const da = String(a?.confirm_date || a?.right_rim_date || '')
    const db = String(b?.confirm_date || b?.right_rim_date || '')
    if (da !== db) return db.localeCompare(da)
    const scA = Number(a?.score ?? a?.detail?.score ?? 0)
    const scB = Number(b?.score ?? b?.detail?.score ?? 0)
    if (scA !== scB) return scB - scA
    return String(a?.code || '').localeCompare(String(b?.code || ''))
  })
}

function buildScopeBody(): CupbScopeBody {
  const body: CupbScopeBody = {
    stock_pool_mode: scopeForm.stock_pool_mode,
    status_filter: scopeForm.status_filter,
  }
  if (scopeForm.trade_date) body.trade_date = scopeForm.trade_date
  if (scopeForm.config_id) body.config_id = scopeForm.config_id
  if (scopeForm.stock_pool_mode === 'industry_board') {
    body.industry_board_codes = [...selectedIndustryBoardCodes.value]
  } else if (scopeForm.stock_pool_mode === 'concept_board') {
    body.concept_board_codes = [...selectedConceptBoardCodes.value]
  } else if (scopeForm.stock_pool_mode === 'stocks') {
    body.stock_codes = parseStockCodes(stockCodesText.value)
  } else if (scopeForm.stock_pool_mode === 'market') {
    body.market_scopes = [...selectedMarketScopes.value]
  }
  if (showCnBoardSegments.value && selectedCnBoardSegments.value.length) {
    body.cn_board_segments = [...selectedCnBoardSegments.value]
  }
  body.price_adjust = scopeForm.use_qfq ? 'qfq' : 'none'
  return body
}

function onPoolModeChange() {
  if (scopeForm.stock_pool_mode === 'market' && !selectedMarketScopes.value.length) {
    selectedMarketScopes.value = ['CN']
  }
}

async function loadConfigs() {
  loadingConfigs.value = true
  try {
    const data = await cupbApi.listConfigs()
    configs.value = data.items || []
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '加载配置失败')
  } finally {
    loadingConfigs.value = false
  }
}

async function onCreate() {
  try {
    await cupbApi.createConfig({ ...createForm })
    showCreate.value = false
    createForm.name = ''
    createForm.description = ''
    createForm.set_default = false
    ElMessage.success('已创建')
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message)
  }
}

function openEdit(row: any) {
  editId.value = row.id
  editJson.value = JSON.stringify(row.config_params || {}, null, 2)
  showEdit.value = true
}

async function onSaveEdit() {
  if (editId.value == null) return
  try {
    const params = JSON.parse(editJson.value)
    await cupbApi.updateConfig(editId.value, { config_params: params })
    showEdit.value = false
    ElMessage.success('已保存')
    await loadConfigs()
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  }
}

async function onSetDefault(id: number) {
  await cupbApi.setDefault(id)
  ElMessage.success('已设为默认')
  await loadConfigs()
}

async function runTrial(force: boolean) {
  if (scopeForm.stock_pool_mode === 'market' && !selectedMarketScopes.value.length) {
    ElMessage.warning('全市场请至少选择 A股 或 港股')
    return
  }
  const loading = force ? forcing : trialing
  loading.value = true
  try {
    const data = await cupbApi.trial({ ...buildScopeBody(), persist: true, force })
    trialItems.value = sortByConfirmDateDesc(data.items || [])
    trialMeta.value = data
    const reused = data.reused ?? 0
    const saved = data.saved ?? 0
    ElMessage.success(
      force
        ? `强制计算完成，命中 ${data.hit_count ?? trialItems.value.length}，入库 ${saved}`
        : `试算完成，命中 ${data.hit_count ?? trialItems.value.length}（利旧 ${reused}，入库 ${saved}）`
    )
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || (force ? '强制计算失败' : '试算失败'))
  } finally {
    loading.value = false
  }
}

async function onTrial() {
  await runTrial(false)
}

async function onForce() {
  await runTrial(true)
}

async function onPrecompute() {
  try {
    await confirmStrategyJob('CUPB', '杯底形态将按当前范围写入预计算。旧命中不一定删除。')
  } catch {
    return
  }
  precomputing.value = true
  try {
    const data = await cupbApi.triggerPrecompute({ ...buildScopeBody(), force: true })
    ElMessage.success(
      `预计算完成 date=${data.trade_date ?? '-'} screened=${data.screened ?? '-'} hit=${data.hit_count ?? '-'} saved=${data.saved ?? '-'}`
    )
    if (data.trade_date) signalRange.value = [data.trade_date, data.trade_date]
    activeTab.value = 'signals'
    await loadSignals()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '预计算失败')
  } finally {
    precomputing.value = false
  }
}

async function loadSignals() {
  const range = signalRange.value
  if (!range || !range[0] || !range[1]) {
    ElMessage.warning('请选择开始日和结束日')
    return
  }
  loadingSignals.value = true
  try {
    const data = await cupbApi.listSignals({
      start_date: range[0],
      end_date: range[1],
      config_id: signalQuery.config_id,
      status: signalQuery.status || undefined,
      code: signalQuery.code || undefined,
      limit: 2000,
    })
    signalItems.value = sortByConfirmDateDesc(data.items || [])
    signalTotal.value = data.total ?? signalItems.value.length
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '查询失败')
  } finally {
    loadingSignals.value = false
  }
}

/** 试算/信号导出列：中文表头 + Excel 列宽（字符宽度） */
const EXPORT_COLS: { key: string; title: string; width: number }[] = [
  { key: 'date', title: '信号日', width: 12 },
  { key: 'code', title: '代码', width: 10 },
  { key: 'name', title: '名称', width: 14 },
  { key: 'status', title: '状态', width: 10 },
  { key: 'ever_confirmed', title: '曾确认', width: 8 },
  { key: 'first_confirm_date', title: '历史确认日', width: 14 },
  { key: 'grade', title: '等级', width: 8 },
  { key: 'volume_score', title: '量价', width: 8 },
  { key: 'board_labels', title: '所属板块', width: 20 },
  { key: 'price_adjust', title: '复权方式', width: 10 },
  { key: 'last_close', title: '收盘', width: 10 },
  { key: 'left_rim_price', title: '左沿', width: 10 },
  { key: 'cup_bottom_price', title: '杯底', width: 10 },
  { key: 'right_rim_price', title: '右沿', width: 10 },
  { key: 'handle_low_price', title: '柄低', width: 10 },
  { key: 'rim', title: '杯口', width: 10 },
  { key: 'cup_depth_pct', title: '杯深%', width: 10 },
  { key: 'handle_retrace_pct', title: '柄回撤%', width: 12 },
  { key: 'dist_to_rim_pct', title: '偏离杯口%', width: 12 },
  { key: 'extended_pivot', title: '买点状态', width: 10 },
  { key: 'left_rim_date', title: '左沿日', width: 12 },
  { key: 'cup_bottom_date', title: '杯底日', width: 12 },
  { key: 'right_rim_date', title: '右沿日', width: 12 },
  { key: 'handle_low_date', title: '柄低日', width: 12 },
  { key: 'confirm_date', title: '确认日', width: 12 },
]

function formatExportCell(key: string, row: any): string | number {
  if (key === 'dist_to_rim_pct') {
    const v = getDistToRim(row)
    return v === null ? '' : v
  }
  if (key === 'extended_pivot') {
    const info = pivotTagInfo(row)
    return info ? info.label : ''
  }
  const raw = row?.[key]
  if (raw == null || raw === '') return ''
  if (key === 'status') {
    const s = String(raw)
    if (s === 'confirmed') return '已确认'
    if (s === 'forming') return '形成中'
    return s
  }
  if (key === 'ever_confirmed') {
    if (raw === true || raw === 'true' || raw === 1 || raw === '1') return '是'
    if (raw === false || raw === 'false' || raw === 0 || raw === '0') return '否'
    return String(raw)
  }
  if (key === 'price_adjust') {
    const p = String(raw)
    if (p === 'qfq') return '前复权'
    if (p === 'none' || p === 'raw') return '不复权'
    return p
  }
  if (key === 'board_labels') {
    if (Array.isArray(raw)) return raw.map((x) => String(x)).filter(Boolean).join('、')
    return String(raw)
  }
  if (typeof raw === 'boolean') return raw ? '是' : '否'
  return raw as string | number
}

/**
 * 导出试算/信号：中文列名。
 * - .xlsx：可保存列宽，Excel/WPS 打开即对齐
 * - .csv：UTF-8 BOM + 中文表头（便于其它工具）
 */
function exportCsv(basename: string, rows: any[]) {
  if (!rows.length) return
  const headers = EXPORT_COLS.map((c) => c.title)
  const dataRows = rows.map((r) => EXPORT_COLS.map((c) => formatExportCell(c.key, r)))
  const aoa = [headers, ...dataRows]

  const ws = XLSX.utils.aoa_to_sheet(aoa)
  ws['!cols'] = EXPORT_COLS.map((c) => ({ wch: c.width }))
  const wb = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(wb, ws, '杯底试算')
  XLSX.writeFile(wb, `${basename}.xlsx`)

  const csvLines = [
    headers.map((h) => `"${String(h).replace(/"/g, '""')}"`).join(','),
    ...dataRows.map((cells) =>
      cells.map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(',')
    ),
  ]
  const blob = new Blob(['\ufeff' + csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${basename}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

function exportTrialCsv() {
  exportCsv(`cupb_trial_${trialMeta.value?.trade_date || 'export'}`, trialItems.value)
  ElMessage.success('已导出试算表：Excel（含列宽）+ CSV（中文列名）')
}

function exportSignalsCsv() {
  exportCsv(
    `cupb_signals_${signalRange.value ? `${signalRange.value[0]}_${signalRange.value[1]}` : 'export'}`,
    signalItems.value
  )
  ElMessage.success('已导出信号表：Excel（含列宽）+ CSV（中文列名）')
}

onMounted(() => {
  loadConfigs()
})
</script>

<style scoped>
.cupb-management { padding: 16px; width: 100%; box-sizing: border-box; }
.page-header { margin-bottom: 16px; }
.page-title { margin: 0; font-size: 22px; }
.page-subtitle { margin: 4px 0 0; color: #666; }
.toolbar { margin-bottom: 12px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.scope-form { max-width: 960px; margin-bottom: 12px; }
.hint { margin-left: 8px; color: #64748b; font-size: 12px; }
.block-hint { display: block; margin: 6px 0 0; margin-left: 0; }
.cn-board-group { display: flex; flex-wrap: wrap; gap: 8px 16px; }
.meta-line { margin: 0 0 8px; color: #64748b; font-size: 13px; }
.w-full { width: 100%; }
.cupb-table-wrap { width: 100%; min-width: 0; }
.cupb-table { width: 100% !important; }
.cupb-table :deep(.el-table__header),
.cupb-table :deep(.el-table__body) { width: 100% !important; }
.cupb-table :deep(.cell) { padding-left: 8px; padding-right: 8px; }
.col-header {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.col-help {
  font-size: 14px;
  color: #94a3b8;
  cursor: help;
  vertical-align: middle;
}
.col-help:hover {
  color: #3b82f6;
}
.col-tip {
  font-size: 12px;
  line-height: 1.5;
  max-width: 280px;
}
.col-tip-pre {
  white-space: pre-line;
}
.metric-val {
  cursor: help;
  border-bottom: 1px dashed #cbd5e1;
}
.detail-section-title {
  margin: 16px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: #334155;
}
.detail-section-title:first-child {
  margin-top: 0;
}
.detail-desc {
  width: 100%;
}
.detail-quality {
  margin: 0;
  font-size: 13px;
  color: #475569;
  line-height: 1.5;
}
.pivot-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  white-space: nowrap;
}
</style>
