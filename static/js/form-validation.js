function mensajeDeCampo(campo) {
	if (campo.validity.badInput) return 'Ingrese un dato válido.';
	if (campo.validity.valueMissing || !campo.value.trim()) return 'Falta completar este campo';
	return campo.validity.valid ? '' : campo.validationMessage;
}

document.querySelectorAll('form[data-validar]').forEach((formulario) => {
	const controles = Array.from(formulario.elements)
		.filter((campo) => campo.required && campo.willValidate)
		.map((campo) => ({ campo, aviso: document.getElementById(`${campo.id}-error`) }));

	if (!controles.length || controles.some(({ aviso }) => !aviso)) return;

	function mostrarValidacion({ campo, aviso }) {
		const mensaje = mensajeDeCampo(campo);
		aviso.hidden = !mensaje;
		aviso.textContent = mensaje;
		if (mensaje) campo.setAttribute('aria-invalid', 'true');
		else campo.removeAttribute('aria-invalid');
		return Boolean(mensaje);
	}

	controles.forEach((control) => {
		const { campo, aviso } = control;
		const descripciones = [campo.getAttribute('aria-describedby'), aviso.id].filter(Boolean);
		campo.setAttribute('aria-describedby', descripciones.join(' '));
		if (aviso.textContent.trim()) campo.setAttribute('aria-invalid', 'true');

		const actualizarAviso = () => {
			if (campo.getAttribute('aria-invalid') === 'true') mostrarValidacion(control);
		};
		campo.addEventListener('input', actualizarAviso);
		campo.addEventListener('change', actualizarAviso);
		campo.addEventListener('blur', () => mostrarValidacion(control));
	});

	formulario.addEventListener('submit', (evento) => {
		const invalidos = controles.filter(mostrarValidacion);
		if (invalidos.length) {
			evento.preventDefault();
			invalidos[0].campo.focus();
		}
	});
});
