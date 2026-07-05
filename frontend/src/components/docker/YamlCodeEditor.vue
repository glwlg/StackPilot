<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { EditorState, Compartment } from '@codemirror/state'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, defaultHighlightStyle, foldGutter, indentOnInput, syntaxHighlighting } from '@codemirror/language'
import { yaml } from '@codemirror/lang-yaml'
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search'
import { drawSelection, dropCursor, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from '@codemirror/view'
import type { Extension } from '@codemirror/state'
import type { ViewUpdate } from '@codemirror/view'

const props = defineProps<{
  modelValue: string
  readonly?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const editorHost = ref<HTMLElement | null>(null)
const editorView = shallowRef<EditorView | null>(null)
const currentLine = ref(1)
const findQuery = ref('')
const activeMatchIndex = ref(-1)
const editableCompartment = new Compartment()
const readOnlyCompartment = new Compartment()

const lineCount = computed(() => Math.max(1, props.modelValue.split(/\r\n|\r|\n/).length))
const matches = computed(() => {
  const needle = findQuery.value
  if (!needle) return []
  const haystack = props.modelValue.toLowerCase()
  const query = needle.toLowerCase()
  const ranges: Array<{ from: number; to: number }> = []
  let index = haystack.indexOf(query)
  while (index >= 0) {
    ranges.push({ from: index, to: index + needle.length })
    index = haystack.indexOf(query, index + Math.max(needle.length, 1))
  }
  return ranges
})
const activeMatchLabel = computed(() => {
  if (!findQuery.value) return '查找'
  if (!matches.value.length) return '0 项'
  return `${activeMatchIndex.value + 1} / ${matches.value.length}`
})

function editorExtensions(): Extension[] {
  return [
    lineNumbers(),
    foldGutter(),
    history(),
    drawSelection(),
    dropCursor(),
    indentOnInput(),
    bracketMatching(),
    syntaxHighlighting(defaultHighlightStyle),
    yaml(),
    highlightActiveLine(),
    highlightActiveLineGutter(),
    highlightSelectionMatches(),
    editableCompartment.of(EditorView.editable.of(!props.readonly)),
    readOnlyCompartment.of(EditorState.readOnly.of(Boolean(props.readonly))),
    keymap.of([indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap]),
    EditorView.lineWrapping,
    EditorView.updateListener.of((update: ViewUpdate) => {
      if (update.docChanged) emit('update:modelValue', update.state.doc.toString())
      if (update.selectionSet || update.docChanged) updateCurrentLine(update.state)
    }),
  ]
}

function updateCurrentLine(state: EditorState) {
  currentLine.value = state.doc.lineAt(state.selection.main.head).number
}

function createEditor() {
  if (!editorHost.value) return
  editorView.value = new EditorView({
    parent: editorHost.value,
    state: EditorState.create({
      doc: props.modelValue,
      extensions: editorExtensions(),
    }),
  })
  updateCurrentLine(editorView.value.state)
}

function syncReadonly() {
  editorView.value?.dispatch({
    effects: [
      editableCompartment.reconfigure(EditorView.editable.of(!props.readonly)),
      readOnlyCompartment.reconfigure(EditorState.readOnly.of(Boolean(props.readonly))),
    ],
  })
}

function revealMatch(index: number, focusEditor = true) {
  const view = editorView.value
  const range = matches.value[index]
  if (!view || !range) return
  activeMatchIndex.value = index
  view.dispatch({
    selection: { anchor: range.from, head: range.to },
    effects: EditorView.scrollIntoView(range.from, { y: 'center' }),
  })
  if (focusEditor) view.focus()
}

function findNext() {
  if (!matches.value.length) return
  revealMatch((activeMatchIndex.value + 1 + matches.value.length) % matches.value.length)
}

function findPrevious() {
  if (!matches.value.length) return
  revealMatch((activeMatchIndex.value - 1 + matches.value.length) % matches.value.length)
}

watch(
  () => props.modelValue,
  (value) => {
    const view = editorView.value
    if (!view || value === view.state.doc.toString()) return
    view.dispatch({
      changes: { from: 0, to: view.state.doc.length, insert: value },
    })
  },
)

watch(() => props.readonly, syncReadonly)
watch(findQuery, () => {
  activeMatchIndex.value = matches.value.length ? 0 : -1
  if (matches.value.length) revealMatch(0, false)
})

onMounted(createEditor)
onBeforeUnmount(() => {
  editorView.value?.destroy()
  editorView.value = null
})
</script>

<template>
  <section class="yaml-editor-shell" :class="{ 'yaml-editor-readonly': readonly }">
    <div class="yaml-editor-toolbar">
      <div class="yaml-editor-meta">
        <span>YAML</span>
        <span>{{ lineCount }} 行</span>
        <span>第 {{ currentLine }} 行</span>
      </div>
      <div class="yaml-editor-search">
        <input v-model="findQuery" class="input input-compact" placeholder="查找" @keyup.enter="findNext" />
        <span class="muted">{{ activeMatchLabel }}</span>
        <button class="btn btn-small" type="button" :disabled="!matches.length" @click="findPrevious">上一个</button>
        <button class="btn btn-small" type="button" :disabled="!matches.length" @click="findNext">下一个</button>
      </div>
    </div>
    <div ref="editorHost" class="yaml-editor-host" />
  </section>
</template>
