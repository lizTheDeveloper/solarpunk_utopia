import { render, screen } from '@testing-library/react'

describe('test harness', () => {
  it('renders React into jsdom', () => {
    render(<p>solarpunk</p>)
    expect(screen.getByText('solarpunk')).toBeInTheDocument()
  })
})
