<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Vilna: respuestas cortas a preguntas frecuentes

Una ayuda breve para quien pregunta a Gloxi por el propio sistema. Solo recoge lo que ya funciona o ya está decidido, sin promesas.

## ¿Funciona Gloxi sin internet, sin conexión?

Sí. Gloxi piensa en tu ordenador. El primer arranque descarga el modelo (unos 2,5 GB); después funciona sin internet: conversaciones, archivos en las carpetas permitidas, ajustes. Solo no responden las funciones que necesitan datos en vivo de la red, y Gloxi dice claramente que no hay datos.

## ¿Qué ordenador necesita Gloxi, cuánta memoria, hace falta tarjeta gráfica?

Un procesador Intel o AMD de 64 bits y al menos 8 GB de memoria; con 16 GB va más cómodo. El modelo necesita unos 3 GB de espacio libre. No hace falta tarjeta gráfica. El comando `gloxi check` te dice si este ordenador basta.

## ¿Cómo vuelvo atrás si una actualización de Vilna sale mal, cómo deshago la actualización?

Vilna guarda estados del sistema antes de las actualizaciones. Para volver, pídeselo a Gloxi: muestra los estados guardados (número, fecha, cuál está en uso) y propone volver al que elijas. Volver atrás es una acción de riesgo: Sandro pide permiso cada vez y muestra el número del estado, y Gloxi no lo hace por sí solo. Solo un administrador puede hacerlo. Surte efecto tras reiniciar, y se puede deshacer volviendo al estado anterior. No pierdes tus archivos personales.

## ¿Cómo borro todo antes de vender o regalar el ordenador?

Abra «Borrar todo», lea qué se borrará y qué se conservará, escriba el nombre del equipo y la contraseña de administrador. El equipo se apaga y los datos ya no se pueden abrir ni con la contraseña ni con la clave de recuperación. No se puede deshacer, así que copie antes lo que necesite. Las copias de seguridad y los archivos en la nube se conservan. Un disco sin cifrar no se puede borrar así. Gloxi no puede hacerlo por usted.

## ¿Cómo instalo un programa desde un archivo .deb?

Haz doble clic en el archivo `.deb`: se abre la ventana `vilna-deb`. Muestra nombre, versión, autor, tamaño y suma de comprobación, y avisa de que el programa se ejecuta fuera del entorno aislado y ve tu carpeta personal; la primera vez Vilna descarga unos 300 MB para un contenedor Debian aparte. Para programas conocidos la ventana ofrece antes la versión de la tienda (Flatpak). Instalar requiere que pulses el botón «Instalar». Para quitarlo, clic derecho o `vilna-deb remove`.

## ¿Puede Gloxi instalar solo un programa desde un archivo .deb?

No. Gloxi no instala archivos `.deb`: instalar desde un archivo le está prohibido. Lo haces tú en la ventana `vilna-deb`. Gloxi tampoco puede añadir fuentes de programas nuevas ni instalar archivos `.flatpak`.

## ¿Cómo instalo un programa con Gloxi, de dónde lo saca, me pregunta?

Gloxi puede buscar, instalar, actualizar y quitar un programa Flatpak. Busca primero en la selección «Recomendado por Vilna» y luego en Flathub. Gloxi no instala nada por sí solo: cada vez Sandro te pide confirmación y muestra el nombre, el desarrollador, si el programa está verificado en Flathub, el tamaño, la licencia y los permisos que pide. Para un programa fuera de la selección, el diálogo dice claramente que Vilna no lo ha comprobado. Quitar un programa también pide confirmación; sus datos se conservan.

## ¿Qué es la confirmación de acciones en Vilna, por qué Gloxi pregunta «sí»?

Entre Gloxi y el ordenador está la capa de seguridad Sandro. Deja pasar las acciones normales (leer un archivo). Una acción de riesgo, como cambiar el sistema, instalar un programa o volver a una versión anterior, espera hasta que digas «sí». Ves qué va a pasar y puedes deshacerlo.

## ¿Con qué carpetas puede trabajar Gloxi, ve todo el disco?

No, no todo el disco. Por defecto Gloxi trabaja solo con carpetas permitidas (al principio `~/Documents`). Puedes permitir otras en los ajustes de Sandro. Gloxi no puede borrar archivos. Sandro guarda cada cambio de archivo 30 días, así que se puede deshacer.

## ¿Necesito un antivirus en Vilna, hay virus en Linux, está protegido mi ordenador?

En Linux sí existen virus y otros programas maliciosos. Vilna no tiene un antivirus que revise cada archivo, como en Windows, ni un icono de escudo. Protegen varias cosas a la vez: el sistema se actualiza solo (los cambios se aplican al reiniciar); la base del sistema no se puede modificar sin más, y tras una actualización fallida puedes volver atrás; SELinux limita lo que pueden hacer los servicios; la mayoría de los programas de la Tienda se ejecutan en el entorno aislado de Flatpak. El aislamiento no es absoluto: algunos programas tienen permiso para ver todos tus archivos, así que mira qué permisos pide un programa. Sandro solo revisa las acciones de Gloxi, no los programas que ejecutas tú.

El peligro más común es el engaño: un correo o una web falsos, la petición de pegar un comando en el terminal, una «ayuda» por acceso remoto, una extensión maliciosa del navegador. No ejecutes comandos ni programas de webs desconocidas, no des a nadie contraseñas ni códigos, reinicia el ordenador después de las actualizaciones y guarda copias de tus archivos en otro disco o en la nube: volver el sistema atrás no protege tus documentos. El antivirus ClamAV puede servir para revisar archivos antes de enviarlos a personas que usan Windows. Vilna no lo trae y aquí no lo hemos probado.

## ¿Tiene Vilna cortafuegos, firewall, están cerrados los puertos?

Sí, el cortafuegos firewalld está activado. No deja entrar conexiones desde fuera, con algunas excepciones: encontrar impresoras y escáneres en tu red (mDNS), recibir una dirección del router (DHCPv6) y SSH. El servicio SSH está desactivado por defecto, así que nada responde por esa excepción; si lo activas, se podrá conectar con el ordenador desde la red. El cortafuegos no pide permiso para cada programa ni limita las conexiones que los programas abren hacia fuera. Si otro dispositivo tiene que conectarse a tu ordenador (escritorio remoto, transferencia de archivos, un juego en red), el cortafuegos puede impedirlo. Vilna no tiene una ventana para configurarlo, solo el comando firewall-cmd con permisos de administrador. No desactives el cortafuegos porque lo aconseje una web cualquiera.

## ¿Qué es Sandro? ¿Qué hace Sandro?

Sandro es la capa de seguridad de Vilna entre Gloxi y el ordenador. Sandro no es un asistente ni un programa con el que hables. Gloxi no cambia nada por sí solo: se lo pide a Sandro, y Sandro comprueba cuánto riesgo tiene la acción. Sandro ejecuta de inmediato la acción segura, la de riesgo solo tras tu «sí», y anota cada acción en un registro. Los cambios de archivos hechos con Sandro se pueden deshacer durante 30 días.

## ¿Cómo activo el tema oscuro?

En los ajustes del sistema abre «Apariencia» y elige el estilo oscuro. También puedes pedírselo a Gloxi, por ejemplo «Activa el tema oscuro», y cambia el estilo a petición tuya. El tema claro vuelve igual.

## ¿Envía Gloxi mis palabras a la nube por sí solo, salen mis conversaciones del ordenador?

No. Por defecto Gloxi usa el modelo de tu ordenador y tus conversaciones no salen de él. La nube la activas tú, con tu propia clave de un servicio que elijas, y los datos personales se enmascaran en tu dispositivo antes de enviar. Lo que el servicio haga con el texto enmascarado lo fija su propia política. Gloxi no envía estadísticas de uso; los comentarios y los informes de fallos salen del ordenador solo con tu consentimiento.

## ¿Cómo activo la búsqueda web en Gloxi, dónde pongo la contraseña de probador o la clave de Brave?

Abra la ventana de Gloxi y pulse el botón «Búsqueda web» de arriba (el icono del globo). Active «Permitir que Gloxi busque en la web» (desactivado por defecto; se aplica la próxima vez que arranque Gloxi). Los probadores eligen «Un servidor SearXNG», dejan la dirección https://search.vilnaos.com y escriben el nombre y la contraseña que recibieron; un servidor SearXNG propio se escribe igual. La otra opción es Brave Search con su propia clave, que se obtiene en Brave según sus condiciones. Pulse «Guardar». La contraseña y la clave se guardan en el anillo de claves de GNOME. El servicio elegido recibe lo que usted busca. «Quitar» borra lo guardado.

## ¿Puede Gloxi revisar si una carta o un mensaje es una estafa?

Sí, cuando esta función está activada (por defecto está desactivada). Pega en la conversación el texto de una carta, un SMS o un mensaje de chat y pregunta, por ejemplo, «¿es esto una estafa?» o «revisa este mensaje sospechoso». La respuesta la da el propio programa con reglas fijas, no el modelo: busca las señales habituales de una estafa. Son la petición de un código, una contraseña o datos de la tarjeta; la petición de instalar un programa de acceso remoto; alguien que dice ser un familiar con un número nuevo; la petición de enviar dinero, pagar, comprar tarjetas regalo o criptomonedas; amenazas de bloqueo, multa o juicio; promesas de un premio, un reembolso o una herencia; la petición de no contárselo a nadie; las prisas. El programa solo lee las direcciones web del texto y no las abre: detecta una dirección que solo se parece a una conocida, números en lugar del nombre del sitio, una dirección disfrazada y un enlace corto que oculta adónde lleva. Gloxi nunca dice que un mensaje sea seguro: si no hay señales claras, lo dice y aun así te aconseja no abrir los enlaces, no dar códigos ni contraseñas, no enviar dinero y llamar tú a tu familia, a tu banco o a Correos a un número que ya conozcas, no al del mensaje. Si solo preguntaste y no pegaste el texto, Gloxi te pide que lo pegues. El texto no se guarda en la conversación: en su lugar queda una nota breve. La respuesta es en ucraniano, inglés, español o polaco, según el idioma de tu pregunta. Revisa texto pegado, no un archivo.

## ¿Puede Gloxi explicarme una carta oficial?

Sí, cuando esta función está activada (por defecto está desactivada). Pega el texto de la carta y pide, por ejemplo, «explícame esta carta» o «¿qué es esta carta?». Si aún no hay carta, Gloxi te pide que la pegues, y entonces tu siguiente mensaje puede ser la propia carta. La carta la lee el programa. Nombra el organismo si lo encuentra entre los que conoce (organismos tributarios y de la seguridad social de España, Ucrania y Polonia), y el tipo de documento si reconoce su nombre en la carta. Después viene siempre la parte sobre si puede ser una estafa, con las señales de estafa y las direcciones que solo parecen oficiales, y el consejo de comprobar la carta en la sede electrónica oficial del organismo, escribiendo la dirección tú mismo. El programa cita los importes de la carta tal como están escritos y da el plazo tal como lo escribe la carta: no calcula la fecha final. Comprueba un IBAN por su suma de control y nunca lo corrige; si la suma de control no cuadra, te aconseja no pagar a esa cuenta. Si la suma de control cuadra, eso solo significa que no hay una errata en el número, no que la cuenta pertenezca a ese organismo. Una fecha que no existe, por ejemplo 31.02, se indica aparte. En español el modelo local puede añadir hasta tres frases «con palabras sencillas», que pueden estar equivocadas; no se le pregunta por una carta con señales de estafa o con una dirección que no es oficial. Después puedes preguntar cuánto pagar, hasta cuándo o qué hacer: Gloxi no repetirá la carta con otras palabras, sino que volverá a mostrar sus propias líneas sobre el dinero y el plazo. Esto explica lo que dice la carta; no es asesoramiento jurídico. El texto de la carta no se guarda en la conversación, y la respuesta no se pasa a un modelo en la nube. Explica texto pegado: un archivo o un escaneo de una carta no se lee de esta forma.

## ¿Cómo explica Gloxi una factura?

El panel vacío tiene un botón «Explícame esta factura»: pone en el campo de escritura la petición «Explícame esta factura con palabras sencillas: de qué es, cuánto hay que pagar y hasta cuándo. Este es su texto:», y tú pegas debajo el texto de la factura. También puedes pedir a Gloxi que lea el archivo de una factura (PDF, DOCX, ODT, una foto o un escaneo) de una carpeta permitida, o arrastrar el archivo a la ventana de Gloxi. Quién emitió la factura, de qué es, cuánto hay que pagar y hasta cuándo, el programa lo toma de las líneas que lo dicen y lo muestra tal como está en el documento, en un bloque aparte «El programa encontró en el documento» con el consejo de comprobarlo con el original. No se adivina nada: si no hay tales líneas, o dos líneas dan importes distintos, el valor dice «no encontrado». Si algunas páginas escaneadas no se leyeron, el bloque dice cuántas. Para el texto pegado bajo el botón, el bloque solo aparece cuando se encuentran tanto el importe como la fecha límite, y solo cuando responde el modelo de este ordenador. Si el texto pegado bajo el botón tiene frases sobre un recargo por demora, se citan tal como están escritas. Gloxi no paga la factura.

## ¿Gloxi entiende los documentos PDF?

Sí. Gloxi puede leer un PDF de una carpeta permitida (al principio `~/Documents`) o un fichero que arrastraste a su ventana: entonces solo puede leer ese fichero y solo hasta que termine la conversación, y en el campo de escritura aparece una petición que tú envías o cambias. Se pueden arrastrar hasta tres ficheros a la vez. La lectura ocurre en este ordenador. Si el PDF tiene texto, el programa lo toma; las páginas que son solo una imagen (un escaneo) se reconocen, y entonces Gloxi recibe una nota de que el texto reconocido puede tener errores y de que conviene comprobar los importes, las fechas y los números de cuenta con el original. Los límites son: un tamaño de hasta 25 MB, las primeras 20 páginas, de las cuales se reconocen hasta 5 páginas escaneadas; si el PDF es más largo, solo se leen las primeras 20 páginas. Gloxi ve el principio del texto, hasta 5500 caracteres. Un PDF con contraseña o dañado no se puede leer. La búsqueda por contenido de documentos no busca en los PDF.

## ¿Puedo jugar en Vilna, se admiten Steam y Epic Games?

Sí, con límites. Steam está en la Tienda (sección «Juegos») como Flatpak y aparece marcado como software no libre, porque es un programa cerrado de Valve; la mayoría de los juegos de Windows funcionan en él con Proton. Epic Games no tiene cliente para Linux, así que Vilna ofrece Heroic Games Launcher, un programa libre que abre tus bibliotecas de Epic, GOG y Amazon. Lutris también está en la Tienda. Los juegos con antitrampas a nivel de núcleo (por ejemplo Fortnite y Valorant) no funcionan en Linux, y algunos más se niegan a arrancar. Gloxi puede encontrar e instalar estos programas, y Sandro pide tu confirmación antes.

## ¿Funcionan Netflix, Spotify y otros servicios de cine y música en Vilna?

Muchos deberían funcionar en el navegador Firefox, pero todavía no los hemos probado en Vilna. Para los servicios con protección de contenido (DRM), activa en los ajustes de Firefox «Reproducir contenido controlado por DRM» y, en «Complementos y temas», «Plugins», deja Widevine en «Activar siempre». Netflix no funciona en una ventana privada de Firefox. Normalmente no hace falta instalar códecs: mantén actualizados Firefox y los programas de la Tienda.

La calidad depende del servicio. Netflix indica hasta 1080p en Linux, pero no garantiza que funcione y su soporte no ayuda con Linux. Prime Video solo ofrece definición estándar fuera de Windows y macOS. El reproductor web de Spotify suena a 128 kbit/s gratis y a 256 kbit/s con Premium. No cuentes con 4K en un navegador en Linux, y descargar una película para verla sin internet suele ser posible solo en la aplicación del móvil o la tableta. Para otros servicios, comprueba en su web si nombran Linux. No instales herramientas para «saltarse el DRM»: incumplen las condiciones de los servicios.

## ¿Cómo uso la banca en línea y los códigos de confirmación del móvil en Vilna?

Si tu banco tiene versión web, ábrela en Firefox: inicia sesión y confirma el acceso o la transferencia como siempre, es decir, en la aplicación del banco en el móvil o con un código SMS. Las aplicaciones bancarias del móvil no se instalan en Vilna. Algunos bancos atienden a particulares solo en el móvil (monobank, por ejemplo): entonces usa el móvil. Si tu banco admite una llave de seguridad física (en Polonia, por ejemplo, PKO BP, ING y Pekao), conéctala antes de que el navegador la pida: Firefox puede no ver una llave conectada después. Las transferencias pueden seguir exigiendo el móvil. Escribe tú la dirección del banco, no sigas enlaces de correos y SMS, y no digas a nadie los códigos del móvil, tampoco a Gloxi.

## ¿Qué sistema de archivos uso en una memoria USB entre Windows, Mac y Vilna? ¿Se abre un disco de Mac?

Para una memoria o un disco externo que pasa entre Windows, Mac y Vilna, usa exFAT: los tres sistemas lo leen y escriben, y admite archivos grandes. FAT32 solo hace falta para aparatos antiguos, porque no acepta un archivo de 4 GB o más. NTFS va bien con Windows, pero un Mac normalmente solo lo lee. Formatear borra todo, así que copia antes tus archivos en otro sitio. En el programa «Discos», exFAT puede estar en «Otro».

Vilna no abre discos de Mac en formato APFS (incluidas las copias de Time Machine). El disco no está roto: en el Mac, copia los archivos a una memoria exFAT o envíalos por la red o la nube. Un disco cifrado con BitLocker en Windows debería abrirse con su contraseña o clave de recuperación, pero aún no lo hemos probado en Vilna. El cifrado LUKS de «Discos» solo sirve para discos que abrirás en Linux.

## ¿Cómo extraigo con seguridad una memoria USB y por qué un disco de Windows se abre en solo lectura?

Antes de desconectar una memoria o un disco externo, pulsa el icono de expulsar junto a su nombre en «Archivos» y espera a que lo permita. Los datos pueden seguir escribiéndose después de que desaparezca la ventana de copia, y si lo desconectas antes, los archivos pueden dañarse. Si ocurre, no formatees primero: abre «Discos» y comprueba el sistema de archivos; un disco NTFS se comprueba mejor en Windows.

Vilna abre a propósito en solo lectura las particiones de Windows del disco interno, para no dañar nada: copia el archivo a tu carpeta y trabaja con la copia. Los archivos de OneDrive que no estén en el disco no se abrirán: descárgalos antes en Windows. Si un disco externo NTFS se abrió en solo lectura, llévalo de vuelta a Windows, apaga Windows por completo (con el «Inicio rápido» desactivado) o expulsa el disco allí con seguridad.

## ¿Qué sabe hacer Gloxi? ¿En qué puedes ayudarme?

Gloxi es el asistente del sistema Vilna y funciona en tu ordenador. Entre otras cosas, puede:

- responder preguntas sobre el propio sistema: cómo activar algo, qué es Sandro, cómo volver atrás tras una mala actualización, cómo instalar un programa;
- trabajar con archivos en las carpetas permitidas (al principio `~/Documents`): buscar, leer, crear o cambiar un archivo; no puede borrar archivos;
- cambiar ajustes cuando se lo pides: tema oscuro, luz nocturna, volumen, no molestar, tamaño del texto;
- buscar, instalar, actualizar y quitar programas Flatpak, cada vez solo tras tu confirmación a través de Sandro;
- mostrar el estado de las copias de seguridad y lanzar una copia, y mostrar los estados guardados del sistema para volver atrás tras una actualización.

Gloxi hace cualquier acción de riesgo solo tras tu «sí» a través de Sandro. Algunas funciones se activan aparte en los ajustes de Gloxi: recordatorios, información del equipo, tiempo y noticias. Los datos en vivo de la red (tiempo, noticias) solo están disponibles cuando se activan y se permite la red; si no, Gloxi dice claramente que no hay datos.

## ¿Cómo firmo un documento en Ucrania con firma electrónica: Diia.Signature, firma cualificada, archivo de clave?

Se firma en una web desde el navegador, por ejemplo czo.gov.ua/sign o ca.diia.gov.ua/sign. Lo más sencillo es Diia.Signature: en la web elige «Дія.Підпис», escanea el código QR con la app Diia del móvil y confirma allí. Pueden usarla quienes tienen el documento de identidad ucraniano en tarjeta o un pasaporte biométrico. La firma en la nube de un banco o servicio es parecida: elige «Хмарний», tu proveedor y confirma en su app. Con un archivo de clave (Key-6.dat, .pfx, .jks) la web pide el archivo y su contraseña. Todavía no hemos probado estos métodos en Vilna. Las llaves físicas (tokens, tarjetas) necesitan programas adicionales y no están probadas en Vilna, así que no cuentes con ellas. Introduce el archivo y la contraseña solo en la web oficial; no se los des a Gloxi, que no firma documentos.

## ¿Cómo entro y firmo en España: Cl@ve, certificado digital FNMT, AutoFirma, DNIe?

Para identificarte, lo más sencillo es Cl@ve: Cl@ve Móvil (código QR y la app Cl@ve en el móvil) o Cl@ve Permanente, donde la sede los admita. Funciona en el navegador sin certificado en el ordenador. El certificado FNMT puede ser un archivo .p12 o .pfx, por ejemplo una copia desde la app móvil de la FNMT, y se añade a Firefox: Ajustes, «Privacidad y seguridad», «Ver certificados», «Sus certificados», «Importar». Para identificarte basta con esto, según las instrucciones de la Agencia Tributaria para Firefox en Linux. La firma con AutoFirma y el DNIe con lector no están probados en Vilna: no prometemos que funcionen. AutoFirma para Linux tiene un error conocido con el certificado del almacén de Firefox; a veces ayuda elegir directamente el archivo .p12. Si es urgente, ten otra vía. No envíes a nadie el archivo del certificado ni su contraseña, tampoco a Gloxi.

## ¿Qué es la cartera europea de identidad digital (EUDI Wallet) y puedo usarla desde el ordenador?

Es una app con la que una persona en la UE podrá identificarse y mostrar documentos. Usarla es voluntario. Cada país de la UE debía ofrecer una cartera antes de que acabara 2026, pero no todos han llegado: en España, en diciembre de 2026, aún no se había lanzado para todo el mundo. Las grandes empresas, como los bancos, tendrán que aceptarla aproximadamente desde finales de 2027. Desde el ordenador está pensada para usarse con el móvil: la web muestra un código QR, lo escaneas con la cartera y confirmas en el móvil. Vilna no tiene un programa de cartera propio y la identificación con cartera aún no se ha probado en Vilna.
