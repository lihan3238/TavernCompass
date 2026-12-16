<script lang="ts">
	let { size = 30 }: { size?: number } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
	<defs>
		<radialGradient id="lg-face" cx="50%" cy="38%" r="65%">
			<stop offset="0" stop-color="#3a2c18" />
			<stop offset="1" stop-color="#16110c" />
		</radialGradient>
	</defs>
	<circle cx="16" cy="16" r="14.6" fill="url(#lg-face)" stroke="#e6b450" stroke-width="1.6" />
	<circle cx="16" cy="16" r="11.2" fill="none" stroke="#a8843f" stroke-width="0.6" stroke-dasharray="1 2.2" />
	<path d="M16 4.2 18.6 16 16 27.8 13.4 16Z" fill="#f0c160" />
	<path d="M16 4.2 18.6 16H13.4Z" fill="#ffe0a0" />
	<path d="M4.2 16 16 13.6 27.8 16 16 18.4Z" fill="#a8843f" />
	<circle cx="16" cy="16" r="1.8" fill="#16110c" stroke="#f0c160" stroke-width="0.8" />
</svg>
