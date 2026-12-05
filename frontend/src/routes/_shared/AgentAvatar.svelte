<script lang="ts">
	export let size: 'launcher' | 'message' = 'message';
	export let active = false;
</script>

<span
	class="agent-avatar"
	class:agent-avatar--launcher={size === 'launcher'}
	class:agent-avatar--active={active}
	aria-hidden="true"
>
	<img src="/lens-mark-a2.svg" alt="" />
</span>

<style>
	.agent-avatar {
		position: relative;
		display: grid;
		width: 36px;
		height: 36px;
		flex: 0 0 auto;
		place-items: center;
		border: 1px solid var(--text-primary);
		border-radius: 50%;
		background: var(--text-primary);
		transition:
			box-shadow var(--motion-fast) var(--ease-standard),
			border-color var(--motion-fast) var(--ease-standard);
	}

	.agent-avatar--launcher {
		width: 22px;
		height: 22px;
		border-radius: 6px;
	}

	.agent-avatar--active {
		border-color: var(--brand-primary);
		box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-primary) 12%, transparent);
	}

	:global(:root[data-theme='dark']) .agent-avatar {
		border-color: var(--surface-card);
		background: var(--surface-card);
	}

	.agent-avatar img {
		display: block;
		width: 52%;
		height: 64%;
		object-fit: contain;
		filter: brightness(0) invert(1);
	}

	:global(:root[data-theme='dark']) .agent-avatar img {
		filter: brightness(0);
	}

	@media (prefers-reduced-motion: reduce) {
		.agent-avatar {
			transition: none;
		}
	}
</style>
