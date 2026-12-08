// Runs a Workflow script with stubbed runtime globals: `agent` answers from a scripted list keyed by agentType.
import fs from 'node:fs'

const [, , scriptPath, scenarioPath] = process.argv
const scenario = JSON.parse(fs.readFileSync(scenarioPath, 'utf8'))
const source = fs.readFileSync(scriptPath, 'utf8').replace(/^export const meta = \{[\s\S]*?\n\}\n/m, '')
const calls = []
const queues = Object.fromEntries(Object.entries(scenario.answers || {}).map(([k, v]) => [k, [...v]]))
const agent = async (prompt, opts = {}) => {
  const key = opts.agentType || 'default'
  calls.push({ agentType: key, label: opts.label || '', prompt })
  const queue = queues[key] || []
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
