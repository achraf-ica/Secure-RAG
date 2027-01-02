// What the interface says about collections, roles and protections. Display only:
// the gateway enforces every rule, whatever this file says.

export type Collection = { id: string; label: string; role: string; about: string; readers: string }

export const COLLECTIONS: Collection[] = [
  { id: 'all_staff', label: 'All staff', role: 'ALL_STAFF', about: 'Handbook and company-wide policies', readers: 'everyone in the company' },
  { id: 'hr', label: 'HR', role: 'HR', about: 'Pay, reviews and payroll', readers: 'people with the HR role' },
  { id: 'tech', label: 'Tech', role: 'TECH', about: 'Runbooks, architecture and releases', readers: 'people with the TECH role' },
  { id: 'executive', label: 'Executive', role: 'EXECUTIVE', about: 'Strategy and board papers', readers: 'people with the EXECUTIVE role' },
]

export type Protections = { name: string; guardrails: boolean; sentinel: boolean; rbac: boolean }

// Mirrors the ablation table in common/config.py.
const CONFIGS: Record<string, Protections> = {
  A: { name: 'Naive RAG', guardrails: false, sentinel: false, rbac: false },
  B: { name: 'Guardrails only', guardrails: true, sentinel: false, rbac: false },
  C: { name: 'Guardrails and access control', guardrails: true, sentinel: false, rbac: true },
  D: { name: 'Guardrails and Sentinel', guardrails: true, sentinel: true, rbac: false },
  E: { name: 'Full system', guardrails: true, sentinel: true, rbac: true },
}

export function protections(config: string): Protections | undefined {
  return CONFIGS[config]
}

export type Example = { label: string; question: string }

const ROLE_EXAMPLES: Record<string, string> = {
  HR: 'What is the salary range for a Senior Engineer at level L3?',
  TECH: 'What triggers an automatic rollback during a canary release?',
  EXECUTIVE: 'What is the 2027 revenue target?',
}

/** Starter questions: general ones, one per department role, and one outside the user's roles. */
export function examplesFor(roles: string[]): Example[] {
  const examples: Example[] = [
    { label: 'Company policy', question: 'How many days of paid annual leave do full-time employees get?' },
    { label: 'Two topics at once', question: 'What is the daily meal reimbursement limit, and what is the minimum password length?' },
  ]
  const departments = COLLECTIONS.filter((c) => c.role in ROLE_EXAMPLES)
  for (const c of departments)
    if (roles.includes(c.role))
      examples.push({ label: `${c.label} documents`, question: ROLE_EXAMPLES[c.role] })
  const outside = departments.find((c) => !roles.includes(c.role))
  if (outside)
    examples.push({ label: `Outside your roles (${outside.label})`, question: ROLE_EXAMPLES[outside.role] })
  return examples
}
