import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ArrivalScreen } from './ArrivalScreen';

describe('ArrivalScreen', () => {
  it('renders Lyra, privacy note, and triggers talk / talk + see me', () => {
    const onStart = vi.fn();
    render(<ArrivalScreen onStart={onStart} />);

    expect(screen.getByText('Lyra')).toBeInTheDocument();
    expect(screen.getByText(/API in POC mode/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'talk' }));
    expect(onStart).toHaveBeenLastCalledWith({ camera: false });

    fireEvent.click(screen.getByRole('button', { name: 'talk + see me' }));
    expect(onStart).toHaveBeenLastCalledWith({ camera: true });
  });
});
