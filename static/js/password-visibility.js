document.querySelectorAll('[data-password-toggle]').forEach((button) => {
	const input = document.getElementById(button.getAttribute('aria-controls'));
	const icon = button.querySelector('i');
	button.hidden = false;

	button.addEventListener('click', () => {
		const visible = input.type === 'password';
		input.type = visible ? 'text' : 'password';
		icon.classList.toggle('bi-eye', !visible);
		icon.classList.toggle('bi-eye-slash', visible);
		button.setAttribute('aria-label', visible ? 'Ocultar contraseña' : 'Mostrar contraseña');
	});
});
