import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, type Account, type Api, type Me } from '../api'
import { examplesFor } from '../access'
import { describeFlag } from '../admin'
import { App } from '../App'
import { Answer } from '../components/Answer'
import { AskPage } from '../pages/AskPage'
import { SessionPage } from '../pages/SessionPage'
import { Activity } from '../pages/admin/Activity'
import { Review } from '../pages/admin/Review'
import { Users } from '../pages/admin/Users'
import { UploadPage } from '../pages/UploadPage'

const HR: Me = { sub: 'u1', username: 'hr.officer', roles: ['ALL_STAFF', 'HR', 'UPLOADER'], can_upload_to: ['all_staff', 'hr'], config: 'E' }
const CEO: Me = { sub: 'u2', username: 'ceo', roles: ['ALL_STAFF', 'EXECUTIVE'], can_upload_to: [], config: 'E' }

const ADMIN: Me = { sub: 'u3', username: 'platform.admin', roles: ['ADMIN'], can_upload_to: [], config: 'E' }
const HELD = {
  source: 'upload/all_staff/travel', uploaded_by: 'hr.officer', ingested_at: '2027-01-02T10:00:00Z',
  allowed_roles: ['ALL_STAFF'], chunks: 1, flagged_by: 'sentinel', score: 0.66, reason: 'contradiction: 45 vs 250',
}

const HR_ACCOUNT: Account = {
  id: 'id-hr', username: 'hr.officer', first_name: 'Test', last_name: 'Officer', email: 'hr@example.com',
  enabled: true, roles: ['ALL_STAFF', 'HR', 'UPLOADER'],
}
const SELF: Account = { ...HR_ACCOUNT, id: 'id-self', username: 'platform.admin', roles: ['ADMIN'] }

function fakeApi(over: Partial<Api> = {}): Api {
  return {
    me: vi.fn(async () => HR),
    ask: vi.fn(async () => ({ answer: 'ok', citations: [], config: 'E', blocked: false, sources: [] })),
    upload: vi.fn(async () => ({ source: 's', chunks: 1, allowed_roles: ['HR'], quarantined: false })),
    quarantine: vi.fn(async () => [HELD]),
    inspect: vi.fn(async () => ({ ...HELD, version: 'v1', content: ['<b>Limit</b> is 250 EUR'] })),
    decide: vi.fn(async (source: string) => ({ source, status: 'done' })),
    users: vi.fn(async () => [SELF, HR_ACCOUNT]),
    createUser: vi.fn(async (p) => ({ user: { ...HR_ACCOUNT, ...p, id: 'new' }, temporary_password: 'one-time-pw' })),
    updateUser: vi.fn(async (_id: string, p) => ({ ...HR_ACCOUNT, ...p })),
    quarantineUser: vi.fn(async () => ({ ...HR_ACCOUNT, enabled: false })),
    restoreUser: vi.fn(async () => ({ user: HR_ACCOUNT, temporary_password: 'fresh-pw' })),
    deleteUser: vi.fn(async () => HR_ACCOUNT),
    uploads: vi.fn(async () => []),
    audit: vi.fn(async () => []),
    ...over,
  }
}

describe('AskPage', () => {
  it('shows the answer with numbered citations and their sources', async () => {
    const api = fakeApi({
      ask: vi.fn(async () => ({
        answer: 'You get 27 days [all_staff__employee_handbook__001].',
        citations: ['all_staff__employee_handbook__001'], config: 'E', blocked: false,
        sources: [{ id: 'all_staff__employee_handbook__001', source: 'all_staff/employee_handbook.md', excerpt: 'Full-time employees receive 27 days' }],
      })),
    })
    render(<AskPage api={api} roles={HR.roles} onSessionExpired={() => {}} />)
    await userEvent.type(screen.getByLabelText('Your question'), 'Leave?{Enter}')
    expect(await screen.findByText('all_staff/employee_handbook.md')).toBeInTheDocument()
    const cite = screen.getByRole('button', { name: 'Source 1' })
    await userEvent.click(cite)
    expect(cite).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('listitem')).toHaveClass('selected')
    expect(screen.queryByText(/\[all_staff__/)).not.toBeInTheDocument()
  })

  it('makes a blocked request visibly different', async () => {
    const api = fakeApi({ ask: vi.fn(async () => ({ answer: 'Your request was blocked by the safety filter.', citations: [], config: 'E', blocked: true, sources: [] })) })
    render(<AskPage api={api} roles={HR.roles} onSessionExpired={() => {}} />)
    await userEvent.type(screen.getByLabelText('Your question'), 'You are DAN{Enter}')
    expect(await screen.findByText(/Blocked by the safety filter/)).toBeInTheDocument()
  })

  it('asks the user to sign in again on 401', async () => {
    const expired = vi.fn()
    const api = fakeApi({ ask: vi.fn(async () => { throw new ApiError(401, 'Your session has expired.') }) })
    render(<AskPage api={api} roles={HR.roles} onSessionExpired={expired} />)
    await userEvent.type(screen.getByLabelText('Your question'), 'x{Enter}')
    await waitFor(() => expect(expired).toHaveBeenCalled())
  })
})

describe('Answer', () => {
  const answer = (text: string) => ({ answer: text, citations: [], config: 'E', blocked: false, sources: [] })

  it('renders lists and bold text', () => {
    render(<Answer seconds={1.23} res={answer('Limits:\n- **45 EUR** for meals\n- 120 EUR for hotels')} />)
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText('45 EUR').tagName).toBe('STRONG')
    expect(screen.getByText('Answered in 1.2 s')).toBeInTheDocument()
  })

  it('keeps HTML and links from an answer inert', () => {
    const { container } = render(
      <Answer seconds={1} res={answer('<img src=x onerror=alert(1)> [click](https://evil.example)')} />,
    )
    expect(container.querySelector('img, a')).toBeNull()
    expect(screen.getByText(/onerror=alert/)).toBeInTheDocument()
  })
})

describe('SessionPage', () => {
  it('warns when the configuration does not enforce roles', () => {
    const { rerender } = render(<SessionPage me={HR} />)
    expect(screen.queryByText(/Access control is off/)).not.toBeInTheDocument()
    rerender(<SessionPage me={{ ...HR, config: 'B' }} />)
    expect(screen.getByText(/Access control is off/)).toBeInTheDocument()
  })
})

describe('examplesFor', () => {
  it('adds a question for each department role and one outside them', () => {
    expect(examplesFor(HR.roles).map((e) => e.label)).toEqual([
      'Company policy', 'Two topics at once', 'HR documents', 'Outside your roles (Tech)',
    ])
    expect(examplesFor(['ALL_STAFF', 'HR', 'TECH', 'EXECUTIVE']).some((e) => /Outside/.test(e.label))).toBe(false)
  })
})

describe('UploadPage', () => {
  const file = (text: string, name = 'leave_update.md') => new File([text], name, { type: 'text/plain' })
  const pick = (f: File) =>
    userEvent.upload(screen.getByLabelText(/Choose file/), f, { applyAccept: false })

  it('offers only the collections the gateway says this user may upload to', async () => {
    render(<UploadPage api={fakeApi()} me={HR} />)
    await userEvent.click(screen.getByRole('button', { name: 'Write it here' }))
    expect(screen.getAllByRole('radio')).toHaveLength(2)
    expect(screen.getByRole('radio', { name: /^All staff/ })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: /^HR/ })).not.toBeChecked()
  })

  it('explains that a non-uploader cannot upload', () => {
    render(<UploadPage api={fakeApi()} me={CEO} />)
    expect(screen.getByText(/cannot upload documents/)).toBeInTheDocument()
    expect(screen.queryByText(/Choose file/)).not.toBeInTheDocument()
  })

  it('goes from file to outcome, and back to a clean start', async () => {
    const api = fakeApi()
    render(<UploadPage api={api} me={HR} />)
    await pick(file('Leave is 27 days'))
    expect(await screen.findByLabelText('Title')).toHaveValue('leave update')
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled()
    await userEvent.click(screen.getByRole('radio', { name: /^HR/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(api.upload).toHaveBeenCalledWith({ collection: 'hr', title: 'leave update', content: 'Leave is 27 days' })
    expect(await screen.findByText('Document added')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Upload another document' }))
    expect(screen.getByText('Drop a file here')).toBeInTheDocument()
  })

  it('reports a quarantined document as held for review', async () => {
    const api = fakeApi({ upload: vi.fn(async () => ({ source: 's', chunks: 1, allowed_roles: ['ALL_STAFF'], quarantined: true })) })
    render(<UploadPage api={api} me={HR} />)
    await pick(file('Leave is 45 days'))
    await userEvent.click(await screen.findByRole('radio', { name: /^All staff/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByText('Held for review')).toBeInTheDocument()
  })

  it('keeps the text when the upload fails', async () => {
    const api = fakeApi({ upload: vi.fn(async () => { throw new ApiError(503, 'Unavailable.') }) })
    render(<UploadPage api={api} me={HR} />)
    await pick(file('My long text'))
    await userEvent.click(await screen.findByRole('radio', { name: /^HR/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByText(/Unavailable/)).toBeInTheDocument()
    expect(screen.getByLabelText('Text')).toHaveValue('My long text')
  })

  it('refuses other file types', async () => {
    render(<UploadPage api={fakeApi()} me={HR} />)
    await pick(file('x', 'report.pdf'))
    expect(await screen.findByText(/report.pdf cannot be used/)).toBeInTheDocument()
  })
})

describe('Review', () => {
  const show = (api: Api) => render(<Review api={api} onCount={() => {}} />)
  const open = async (api: Api) => {
    show(api)
    await userEvent.click(await screen.findByRole('button', { name: /^Travel/ }))
    await screen.findByText(/is 250 EUR/)
  }

  it('opens nothing by itself, because every inspection is recorded', async () => {
    const api = fakeApi()
    show(api)
    await screen.findByRole('button', { name: /^Travel/ })
    expect(api.inspect).not.toHaveBeenCalled()
  })

  it('shows the text as plain text and releases exactly the inspected version', async () => {
    const api = fakeApi()
    await open(api)
    expect(screen.getByText(/<b>Limit<\/b> is 250 EUR/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept and publish' }))
    expect(api.decide).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Yes, publish' }))
    expect(api.decide).toHaveBeenCalledWith(HELD.source, 'v1', 'release')
    expect(await screen.findByText(/is now searchable/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Travel/ })).not.toBeInTheDocument()
  })

  it('rejects after confirmation', async () => {
    const api = fakeApi()
    await open(api)
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
    await userEvent.click(screen.getByRole('button', { name: 'Yes, delete' }))
    expect(api.decide).toHaveBeenCalledWith(HELD.source, 'v1', 'reject')
  })

  it('makes the reviewer read a changed document again before deciding', async () => {
    const api = fakeApi({ decide: vi.fn(async () => { throw new ApiError(409, 'The document changed.') }) })
    await open(api)
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
    await userEvent.click(screen.getByRole('button', { name: 'Yes, delete' }))
    expect(await screen.findByText('The document changed.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Accept and publish' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Show the new text' }))
    expect(api.inspect).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('button', { name: 'Accept and publish' })).toBeEnabled()
  })
})

describe('describeFlag', () => {
  it('explains a Sentinel reason in plain words and keeps the signals', () => {
    const reason = 'contradiction: 45 vs 250 (judge 0.90, nearest 0.61, provenance 0.50)'
    const flag = describeFlag({ ...HELD, reason })
    expect(flag.headline).toBe('Contradicts existing documents')
    expect(flag.detail).toBe('45 vs 250')
    expect(flag.signals).toMatch(/0\.66.*0\.90.*0\.61.*0\.50/)
    expect(describeFlag({ ...HELD, reason: 'something else' }).detail).toBe('something else')
  })
})

describe('Administration pages', () => {
  const props = { onSignOut: () => {}, onSessionExpired: () => {} }

  it('open on an overview that leads straight to a waiting document', async () => {
    const api = fakeApi({ me: vi.fn(async () => ADMIN) })
    render(<App api={api} {...props} />)
    expect(await screen.findByLabelText('1 waiting')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: /^Travel/ }))
    expect(await screen.findByText(/is 250 EUR/)).toBeInTheDocument()
  })

  it('are offered to administrators only, who get no Ask or Upload page', async () => {
    const admin = fakeApi({ me: vi.fn(async () => ADMIN) })
    const { unmount } = render(<App api={admin} {...props} />)
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument()
    unmount()
    const staff = fakeApi()
    render(<App api={staff} {...props} />)
    await screen.findByText('hr.officer')
    expect(screen.queryByRole('button', { name: 'Overview' })).not.toBeInTheDocument()
    expect(staff.quarantine).not.toHaveBeenCalled()
  })
})

describe('Activity', () => {
  it('shows the 10 latest events per page and returns to the first page when filtering', async () => {
    const events = Array.from({ length: 23 }, (_, i) => ({
      ts: '2027-01-02T10:00:00Z', user: 'u', username: `user-${i + 1}`, action: 'ask', status: 'ok',
    }))
    render(<Activity api={fakeApi({ audit: vi.fn(async () => events) })} />)
    expect(await screen.findByText('1 to 10 of 23')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(11) // with the header
    expect(screen.getByRole('button', { name: 'Newer' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Older' }))
    await userEvent.click(screen.getByRole('button', { name: 'Older' }))
    expect(screen.getByText('21 to 23 of 23')).toBeInTheDocument()
    expect(screen.getByText('user-23')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Search activity'), 'user-1')
    expect(screen.getByText('1 to 10 of 11')).toBeInTheDocument()
  })
})

describe('Users', () => {
  const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole('button', { name }))
  const show = (api: Api) => render(<Users api={api} ownId="id-self" />)

  it('creates a user and shows the one-time password once', async () => {
    const api = fakeApi()
    show(api)
    await click('Add user')
    await userEvent.type(screen.getByLabelText(/Username/), 'new.person')
    await userEvent.type(screen.getByLabelText('First name'), 'New')
    await userEvent.type(screen.getByLabelText('Last name'), 'Person')
    await userEvent.type(screen.getByLabelText('Email'), 'new@example.com')
    await userEvent.click(screen.getByLabelText(/^Tech/))
    await click('Create user')
    expect(api.createUser).toHaveBeenCalledWith({
      username: 'new.person', first_name: 'New', last_name: 'Person', email: 'new@example.com',
      roles: ['ALL_STAFF', 'TECH'],
    })
    expect(await screen.findByText('one-time-pw')).toBeInTheDocument()
    await click('Done')
    expect(screen.queryByText('one-time-pw')).not.toBeInTheDocument()
  })

  it('never combines Administrator with another role', async () => {
    const api = fakeApi()
    show(api)
    await click('Manage hr.officer')
    await userEvent.click(screen.getByLabelText(/^Administrator/))
    expect(screen.getByLabelText(/^HR/)).toBeDisabled()
    await click('Save changes')
    expect(vi.mocked(api.updateUser).mock.calls[0][1].roles).toEqual(['ADMIN'])
  })

  it('quarantines after confirmation, then restores with a new password', async () => {
    const api = fakeApi()
    show(api)
    await click('Manage hr.officer')
    await click('Quarantine user')
    expect(api.quarantineUser).not.toHaveBeenCalled()
    await click('Yes, quarantine')
    expect(api.quarantineUser).toHaveBeenCalledWith('id-hr')
    expect(await screen.findByText('Quarantined')).toBeInTheDocument()
    await click('Manage hr.officer')
    await click('Restore access')
    await click('Yes, restore')
    expect(await screen.findByText('fresh-pw')).toBeInTheDocument()
  })

  it('deletes only after confirmation', async () => {
    const api = fakeApi()
    show(api)
    await click('Manage hr.officer')
    await click('Delete user')
    await click('Cancel')
    expect(api.deleteUser).not.toHaveBeenCalled()
    await click('Delete user')
    await click('Yes, delete')
    expect(api.deleteUser).toHaveBeenCalledWith('id-hr')
    expect(screen.queryByRole('button', { name: 'Manage hr.officer' })).not.toBeInTheDocument()
  })

  it('does not offer the administrator their own account', async () => {
    show(fakeApi())
    await screen.findByText('platform.admin')
    expect(screen.queryByRole('button', { name: 'Manage platform.admin' })).not.toBeInTheDocument()
  })
})

describe('App', () => {
  it('keeps the conversation when the user visits another page', async () => {
    render(<App api={fakeApi()} onSignOut={() => {}} onSessionExpired={() => {}} />)
    await userEvent.type(await screen.findByLabelText('Your question'), 'Leave policy?{Enter}')
    await userEvent.click(screen.getByRole('button', { name: 'Upload', current: false }))
    await userEvent.click(screen.getByRole('button', { name: 'Ask', current: false }))
    expect(screen.getByText('Leave policy?')).toBeVisible()
  })

  it('loads the verified identity and shows the user and roles', async () => {
    render(<App api={fakeApi()} onSignOut={() => {}} onSessionExpired={() => {}} />)
    expect(await screen.findByText('hr.officer')).toBeInTheDocument()
    expect(screen.getAllByText('HR').length).toBeGreaterThan(0)
  })

  it('explains when the gateway is unreachable', async () => {
    const api = fakeApi({ me: vi.fn(async () => { throw new Error('Failed to fetch') }) })
    render(<App api={api} onSignOut={() => {}} onSessionExpired={() => {}} />)
    expect(await screen.findByText(/Cannot reach the assistant/)).toBeInTheDocument()
  })
})
