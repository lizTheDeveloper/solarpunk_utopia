import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import LoginPage from './LoginPage';

const login = vi.fn();
const register = vi.fn();
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ login, register }) }));

function renderPage() {
  return render(<MemoryRouter><LoginPage /></MemoryRouter>);
}

describe('LoginPage', () => {
  beforeEach(() => { login.mockReset(); register.mockReset(); });

  it('signs in with name and password', async () => {
    login.mockResolvedValue(undefined);
    renderPage();
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long passphrase' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(login).toHaveBeenCalledWith('alice', 'a long passphrase'));
    expect(register).not.toHaveBeenCalled();
  });

  it('cannot submit without a password', () => {
    renderPage();
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'alice' } });
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeDisabled();
  });

  it('create account checks the confirmation and calls register', async () => {
    register.mockResolvedValue(undefined);
    renderPage();
    fireEvent.click(screen.getByRole('tab', { name: 'Create account' }));
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'bob' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long passphrase' } });
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'different one!!' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('do not match');
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'a long passphrase' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await waitFor(() => expect(register).toHaveBeenCalledWith('bob', 'a long passphrase'));
  });

  it('a taken name explains itself', async () => {
    register.mockRejectedValue({ response: { status: 409 } });
    renderPage();
    fireEvent.click(screen.getByRole('tab', { name: 'Create account' }));
    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'bob' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long passphrase' } });
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'a long passphrase' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('already taken');
  });
});
