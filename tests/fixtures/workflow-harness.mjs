// Runs a Workflow script with stubbed runtime globals: `agent` answers from a scripted list keyed by label
// (`byLabel`, checked first) or by agentType; the last answer of a list repeats.
import fs from 'node:fs'

const [, , scriptPath, scenarioPath] = process.argv
const scenario = JSON.parse(fs.readFileSync(scenarioPath, 'utf8'))
const source = fs.readFileSync(scriptPath, 'utf8').replace(/^export const meta = \{[\s\S]*?\n\}\n/m, '')
const calls = []
const copy = (lists) => Object.fromEntries(Object.entries(lists || {}).map(([k, v]) => [k, [...v]]))
const queues = copy(scenario.answers)
const labelQueues = copy(scenario.byLabel)
const agent = async (prompt, opts = {}) => {
  const key = opts.agentType || 'default'
  const label = opts.label || ''
  calls.push({ agentType: key, label, prompt, model: opts.model ?? null, effort: opts.effort ?? null })
  const queue = labelQueues[label] || queues[key] || []
  return queue.length > 1 ? queue.shift() : (queue[0] ?? null)
}
const parallel = async (thunks) => Promise.all(thunks.map(t => t()))
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const run = new AsyncFunction('args', 'agent', 'phase', 'log', 'parallel', 'pipeline', 'budget', source)
try {
  const result = await run(scenario.args, agent, () => {}, () => {}, parallel, null, {})
  process.stdout.write(JSON.stringify({ result, calls }))
} catch (error) {
  process.stdout.write(JSON.stringify({ error: String(error), calls }))
  process.exitCode = 1
}
