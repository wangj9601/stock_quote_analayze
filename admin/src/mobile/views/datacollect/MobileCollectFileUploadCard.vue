<script setup lang="ts">
import { ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import {
  extractCollectErrorMessage,
  getCollectAuthHeader,
} from '@/composables/useDataCollect'

interface UploadQueueItem {
  id: number
  file: File
  name: string
  sizeText: string
  progress: number
  status: 'uploading' | 'success' | 'error'
  message: string
}

interface Props {
  actionUrl: string
  accept: string
  multiple?: boolean
  extraData?: Record<string, string>
  buttonLabel?: string
  helperText?: string
  allowedExtensions?: string[]
  filenameWarningPattern?: RegExp
  filenameWarningMessage?: string
}

const props = withDefaults(defineProps<Props>(), {
  multiple: false,
  extraData: () => ({}),
  buttonLabel: '选择文件并上传',
  helperText: '',
  allowedExtensions: () => [],
  filenameWarningPattern: undefined,
  filenameWarningMessage: '',
})

const emit = defineEmits<{
  (e: 'uploaded', responseData: any): void
}>()

const fileInputRef = ref<HTMLInputElement | null>(null)
const items = ref<UploadQueueItem[]>([])
let seq = 0

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function triggerFilePicker(): void {
  fileInputRef.value?.click()
}

function validateFile(file: File): boolean {
  const lower = (file.name || '').toLowerCase()
  if (props.allowedExtensions.length > 0) {
    const ok = props.allowedExtensions.some((ext) => lower.endsWith(ext.toLowerCase()))
    if (!ok) {
      ElMessage.error(`仅支持 ${props.allowedExtensions.join(' / ')} 格式文件`)
      return false
    }
  }
  if (props.filenameWarningPattern && !props.filenameWarningPattern.test(file.name)) {
    ElMessage.warning(
      props.filenameWarningMessage ||
        `文件名 ${file.name} 不符合建议命名格式，采集任务可能无法自动匹配`
    )
  }
  return true
}

async function uploadItem(item: UploadQueueItem): Promise<void> {
  item.status = 'uploading'
  item.progress = 0
  item.message = ''

  const formData = new FormData()
  if (props.extraData) {
    for (const [k, v] of Object.entries(props.extraData)) {
      if (v !== undefined && v !== null && String(v).trim() !== '') {
        formData.append(k, String(v).trim())
      }
    }
  }
  formData.append('file', item.file)

  try {
    const response = await axios.post(props.actionUrl, formData, {
      headers: {
        ...getCollectAuthHeader(),
      },
      onUploadProgress: (evt) => {
        if (evt.total && evt.total > 0) {
          item.progress = Math.min(99, Math.round((evt.loaded * 100) / evt.total))
        }
      },
    })
    const resData = response.data
    if (resData && resData.success) {
      item.progress = 100
      item.status = 'success'
      item.message = resData.message || '上传成功'
      ElMessage.success(item.message)
      emit('uploaded', resData)
    } else {
      item.status = 'error'
      item.message = (resData && (resData.message || resData.detail)) || '文件上传失败'
      ElMessage.error(item.message)
    }
  } catch (err: unknown) {
    item.status = 'error'
    item.message = extractCollectErrorMessage(err, '文件上传出错，请重试')
    ElMessage.error(item.message)
  }
}

async function handleFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const fileList = input.files
  if (!fileList || fileList.length === 0) return

  const selectedFiles = Array.from(fileList)
  // 清空 input.value，确保同文件失败重试或重选可再次触发 change
  input.value = ''

  for (const file of selectedFiles) {
    if (!validateFile(file)) continue
    const newItem: UploadQueueItem = {
      id: ++seq,
      file,
      name: file.name,
      sizeText: formatFileSize(file.size),
      progress: 0,
      status: 'uploading',
      message: '',
    }
    if (props.multiple) {
      items.value = [newItem, ...items.value].slice(0, 8)
    } else {
      items.value = [newItem]
    }
    await uploadItem(newItem)
  }
}

function retryUpload(item: UploadQueueItem): void {
  if (item.status === 'uploading') return
  void uploadItem(item)
}

function clearQueue(): void {
  items.value = []
}

defineExpose({ clearQueue })
</script>

<template>
  <div class="m-upload-box">
    <input
      ref="fileInputRef"
      type="file"
      class="m-upload-native-input"
      :accept="accept"
      :multiple="multiple"
      @change="handleFileChange"
    />

    <button
      type="button"
      class="m-upload-trigger"
      @click="triggerFilePicker"
    >
      <el-icon class="m-upload-icon"><UploadFilled /></el-icon>
      <span class="m-upload-btn-text">{{ buttonLabel }}</span>
    </button>

    <p v-if="helperText" class="m-upload-helper">{{ helperText }}</p>

    <div v-if="items.length > 0" class="m-upload-list">
      <div
        v-for="item in items"
        :key="item.id"
        class="m-upload-item"
        :class="`is-${item.status}`"
      >
        <div class="m-upload-item-head">
          <div class="m-upload-item-meta">
            <span class="m-upload-item-name">{{ item.name }}</span>
            <span class="m-upload-item-size m-num">{{ item.sizeText }}</span>
          </div>
          <span class="m-upload-item-status m-num">
            <template v-if="item.status === 'uploading'">{{ item.progress }}%</template>
            <template v-else-if="item.status === 'success'">已上传</template>
            <template v-else>失败</template>
          </span>
        </div>

        <div class="m-upload-progress-track" role="progressbar" :aria-valuenow="item.progress" aria-valuemin="0" aria-valuemax="100">
          <div
            class="m-upload-progress-fill"
            :class="`is-${item.status}`"
            :style="{ width: `${item.progress}%` }"
          />
        </div>

        <div v-if="item.message || item.status === 'error'" class="m-upload-item-foot">
          <span class="m-upload-item-msg">{{ item.message }}</span>
          <button
            v-if="item.status === 'error'"
            type="button"
            class="m-upload-retry-btn"
            @click="retryUpload(item)"
          >
            重试上传
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.m-upload-box {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-upload-native-input {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.m-upload-trigger {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  min-height: 52px;
  padding: 10px 14px;
  border: 1.5px dashed var(--m-brand);
  border-radius: var(--m-radius-md);
  background: var(--m-brand-soft);
  color: var(--m-brand);
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: opacity 0.15s ease;
}

.m-upload-trigger:active {
  opacity: 0.8;
}

.m-upload-icon {
  font-size: 20px;
}

.m-upload-helper {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--m-muted);
}

.m-upload-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-upload-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border: 1px solid var(--m-border);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface-2);
}

.m-upload-item.is-error {
  border-color: var(--m-rise);
  background: var(--m-rise-soft);
}

.m-upload-item.is-success {
  border-color: var(--m-fall);
}

.m-upload-item-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.m-upload-item-meta {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.m-upload-item-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--m-ink);
  word-break: break-all;
}

.m-upload-item-size {
  font-size: 11px;
  color: var(--m-muted);
}

.m-upload-item-status {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--m-brand);
}

.m-upload-item.is-success .m-upload-item-status {
  color: var(--m-fall);
}

.m-upload-item.is-error .m-upload-item-status {
  color: var(--m-rise);
}

.m-upload-progress-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--m-divider);
  overflow: hidden;
}

.m-upload-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--m-brand);
  transition: width 0.2s ease;
}

.m-upload-progress-fill.is-success {
  background: var(--m-fall);
}

.m-upload-progress-fill.is-error {
  background: var(--m-rise);
}

.m-upload-item-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-upload-item-msg {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 12px;
  color: var(--m-muted);
  word-break: break-word;
}

.m-upload-item.is-error .m-upload-item-msg {
  color: var(--m-rise);
}

.m-upload-retry-btn {
  flex-shrink: 0;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--m-rise);
  border-radius: var(--m-radius-sm);
  background: var(--m-surface);
  color: var(--m-rise);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
</style>
