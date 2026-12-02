<script lang="ts">
	export let label: string;
	export let type: 'button' | 'submit' = 'button';
	export let variant: 'primary' | 'quiet' | 'danger' = 'primary';
	export let disabled = false;
	export let busy = false;
	export let className = '';
	export let onClick: () => void = () => {};

	$: variantClass = variant === 'quiet' ? 'btn--ghost' : `btn--${variant}`;
</script>

<button
	{type}
	class={`btn ${variantClass} ${className}`.trim()}
	disabled={disabled || busy}
	aria-busy={busy}
	on:click={onClick}
>
	{#if busy}<span class="button-busy-mark button-spinner" aria-hidden="true"></span>{/if}
	<span>{label}</span>
	<slot />
</button>

<style>
	.button-busy-mark {
		display: inline-block;
		width: 14px;
		height: 14px;
		border: 2px solid currentColor;
		border-right-color: transparent;
		border-radius: 50%;
	}
</style>
