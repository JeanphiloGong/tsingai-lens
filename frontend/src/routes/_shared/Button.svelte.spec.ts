import { expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import Button from './Button.svelte';

it('exposes the labeled action variant and busy state', async () => {
	const onClick = vi.fn();
	const screen = render(Button, {
		label: 'Retry',
		variant: 'quiet',
		busy: true,
		onClick
	});

	await expect.element(screen.getByRole('button', { name: 'Retry' })).toBeDisabled();
	await expect
		.element(screen.getByRole('button', { name: 'Retry' }))
		.toHaveAttribute('aria-busy', 'true');
	await expect.element(screen.getByRole('button', { name: 'Retry' })).toHaveClass('btn--ghost');
});
