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

Abra «Borrar todo» en la lista de programas. La ventana muestra qué se borrará: todas las cuentas, archivos, programas, ajustes y contraseñas de este equipo, y enumera las cuentas que se borrarán. También indica los discos y particiones que se quedan como están, por ejemplo Windows u otros discos, y pueden contener sus archivos. Las copias de seguridad y los archivos en la nube se conservan, y debe quitar usted este equipo de sus cuentas en línea.

Para confirmar, escriba el nombre de este equipo: el botón «Borrar todo» solo se activa cuando el nombre coincide. Después el sistema pide la contraseña de administrador; si cierra esa ventana de contraseña, no se borra nada. Puede hacer lo mismo en un terminal: `vilna-erase status` muestra qué se borrará y qué se conservará, y `vilna-erase now` borra después de escribir el nombre del equipo y la contraseña de administrador.

Después del borrado, el equipo se apaga y los datos ya no se pueden abrir ni con la contraseña ni con la clave de recuperación. No se puede deshacer, así que copie antes lo que necesite. Luego habrá que instalar Vilna de nuevo. Si el borrado no ha terminado, el equipo no se apaga y avisa de que no lo entregue todavía. Un disco sin cifrar no se puede borrar así. Gloxi no puede hacerlo por usted.

## ¿Cómo elimino a una persona de este equipo y qué pasa con sus datos?

Un administrador elimina a la persona en Configuración, en Usuarios, y elige si borrar sus archivos. Copie antes lo necesario, por ejemplo en una memoria USB: los archivos borrados no se pueden recuperar. Las huellas dactilares, lo que Gloxi y Sandro guardaban sobre la persona, su registro y sus archivos temporales desaparecen con la cuenta en cualquier caso; los archivos conservados solo los podrá abrir un administrador. Pueden quedar copias: los estados anteriores del sistema aún incluyen la cuenta, y volver a uno puede recuperarla. Las copias de seguridad, otros discos, memorias USB y nubes no se tocan.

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

## ¿Puede Gloxi mostrar las noticias, de dónde saca los titulares?

Sí, cuando esta función está activada en los ajustes de Gloxi (está desactivada por defecto). Gloxi lee solo las fuentes del catálogo que tú mismo elegiste y muestra los titulares con el nombre de la fuente, la hora y el enlace. No devuelve el texto de los artículos y no inventa nada: si no hay red o la fuente no respondió, dice claramente que no hay noticias. Las noticias son datos en vivo, así que necesitan acceso a la red, y Gloxi pide permiso para ello.

## ¿Puede Gloxi decirme qué ordenador tengo, el disco, la memoria, la batería, el Wi-Fi?

Sí, cuando la herramienta de hardware está activada (está desactivada por defecto). Gloxi solo lee: el modelo del procesador, la memoria, la tarjeta gráfica, el espacio libre en los discos, el desgaste y la carga de la batería, la velocidad y la señal del Wi-Fi o del cable, y qué servicios del sistema han fallado. No muestra números de serie, direcciones MAC e IP, nombres de redes, el nombre del ordenador ni el nombre de usuario. Esta herramienta no mide la velocidad de internet. Los controladores en Vilna llegan con el kernel y la actualización del sistema, así que la respuesta a «¿hay que actualizar los controladores?» es actualizar el sistema.

## ¿Cómo pongo un recordatorio o una alarma con Gloxi?

Di, por ejemplo, «recuérdame a las 18:00 comprar pan» o «dentro de 20 minutos apaga la cocina». Gloxi pone el recordatorio, y un servicio aparte lo muestra a su hora. Un recordatorio de una sola vez no se repite después de mostrarse. Puedes ver y cancelar los recordatorios con palabras, y una cancelación se puede deshacer. Esta función se activa en los ajustes de Gloxi (está desactivada por defecto) y no necesita la red.

Un recordatorio que se repite, incluida una alarma, se puede pedir cada día, los días laborables, los fines de semana, cada semana, cada dos semanas, cada mes o cada año. Suena a la misma hora del reloj local, así que el cambio al horario de verano o de invierno no lo desplaza. Las repeticiones semanales y menos frecuentes se cuentan desde la primera vez: «cada mes el día 31» suena el último día de un mes más corto, y otra vez el 31 cuando el mes tiene ese día. Cada año el 29 de febrero suena el 28 de febrero en un año no bisiesto, y otra vez el 29 de febrero en un año bisiesto. Gloxi pone una repetición semanal, mensual o anual solo cuando está claro desde qué día empezar; si no, pregunta en vez de inventar una fecha. Gloxi no pone una repetición con final, como «hasta marzo» o «5 veces», y lo dice.

Si el ordenador estaba apagado, un recordatorio perdido se muestra una vez al encenderlo, marcado como atrasado cuando han pasado más de 5 minutos. Uno que se repite pasa después a la siguiente vez futura y no muestra cada vez perdida por separado.

Cancelar un recordatorio que se repite cancela toda la serie. También se puede saltar solo una vez de un recordatorio que se repite: esa vez no suena y la serie continúa.

## ¿Cómo traigo la memoria de otro asistente a Gloxi?

Abra la ventana de Gloxi y pulse el botón «Lo que Gloxi recuerda sobre usted» de arriba, y luego «Traer la memoria de otro asistente». Pida a su antiguo asistente que escriba lo que recuerda sobre usted y las instrucciones que usted le dio (el botón «Copiar la petición» copia esa petición) y pegue la respuesta. O pulse «Elegir un archivo…» y elija un archivo .md o .txt, o un archivo ZIP con esos archivos. Gloxi no trae un historial de chat completo. Todo se queda en este ordenador. Lo mismo se hace en la línea de comandos con `gloxi memory import`: un archivo, o `-` para el texto pegado.

Pulse «Mostrar las entradas»: Gloxi muestra las entradas que encontró, y ninguna está marcada de antemano. Solo se guardan las que usted marque y guarde con «Guardar los marcados». En la línea de comandos, `gloxi memory import` sin `--keep` solo muestra las entradas numeradas y no guarda nada; para guardar, ejecútelo otra vez con `--keep` y los números, por ejemplo `--keep 1,3-5`.

Una entrada que Gloxi ya recuerda está marcada como «Ya se recuerda» y no se guarda por segunda vez. Las contraseñas y los secretos, los números de tarjetas de pago y los IBAN que Gloxi reconoce no se muestran y nunca se guardan. Una entrada que parece una orden al asistente recibe la nota «Parece una orden al asistente: compruébelo»; solo se guarda si usted la marca. Gloxi recuerda como máximo 50 datos.

## ¿Cómo activo la búsqueda web en Gloxi, dónde pongo la contraseña de probador o la clave de Brave?

Abra la ventana de Gloxi y pulse el botón «Búsqueda web» de arriba (el icono del globo). Active «Permitir que Gloxi busque en la web» (desactivado por defecto; se aplica la próxima vez que arranque Gloxi). Los probadores eligen «Un servidor SearXNG», dejan la dirección https://search.vilnaos.com y escriben el nombre y la contraseña que recibieron; un servidor SearXNG propio se escribe igual. La otra opción es Brave Search con su propia clave, que se obtiene en Brave según sus condiciones. Pulse «Guardar». La contraseña y la clave se guardan en el anillo de claves de GNOME. El servicio elegido recibe lo que usted busca. «Quitar» borra lo guardado.

## ¿Sabe Gloxi el tiempo, de dónde lo saca?

Gloxi obtiene el tiempo y la previsión de 1–7 días de Open-Meteo, cuando la herramienta del tiempo está activada y has permitido la red. En la petición solo van las coordenadas redondeadas a 0,1°, sin el nombre del lugar. Si falta la herramienta o la red está desactivada, Gloxi dice claramente que no hay datos, en vez de inventar una temperatura o una previsión.

## ¿Puede Gloxi revisar si una carta o un mensaje es una estafa?

Sí, cuando esta función está activada (por defecto está desactivada). Pega en la conversación el texto de una carta, un SMS o un mensaje de chat y pregunta, por ejemplo, «¿es esto una estafa?» o «revisa este mensaje sospechoso». La respuesta la da el propio programa con reglas fijas, no el modelo: busca las señales habituales de una estafa. Son la petición de un código, una contraseña o datos de la tarjeta; la petición de instalar un programa de acceso remoto; alguien que dice ser un familiar con un número nuevo; la petición de enviar dinero, pagar, comprar tarjetas regalo o criptomonedas; amenazas de bloqueo, multa o juicio; promesas de un premio, un reembolso o una herencia; la petición de no contárselo a nadie; las prisas. El programa solo lee las direcciones web del texto y no las abre: detecta una dirección que solo se parece a una conocida, números en lugar del nombre del sitio, una dirección disfrazada y un enlace corto que oculta adónde lleva. Gloxi nunca dice que un mensaje sea seguro: si no hay señales claras, lo dice y aun así te aconseja no abrir los enlaces, no dar códigos ni contraseñas, no enviar dinero y llamar tú a tu familia, a tu banco o a Correos a un número que ya conozcas, no al del mensaje. Si solo preguntaste y no pegaste el texto, Gloxi te pide que lo pegues. El texto no se guarda en la conversación: en su lugar queda una nota breve. La respuesta es en ucraniano, inglés, español o polaco, según el idioma de tu pregunta. Revisa texto pegado, no un archivo.

## ¿Puede Gloxi explicarme una carta oficial?

Sí, cuando esta función está activada (por defecto está desactivada). Pega el texto de la carta y pide, por ejemplo, «explícame esta carta» o «¿qué es esta carta?». Si aún no hay carta, Gloxi te pide que la pegues, y entonces tu siguiente mensaje puede ser la propia carta. La carta la lee el programa. Nombra el organismo si lo encuentra entre los que conoce (organismos tributarios y de la seguridad social de España, Ucrania y Polonia), y el tipo de documento si reconoce su nombre en la carta. Después viene siempre la parte sobre si puede ser una estafa, con las señales de estafa y las direcciones que solo parecen oficiales, y el consejo de comprobar la carta en la sede electrónica oficial del organismo, escribiendo la dirección tú mismo. El programa cita los importes de la carta tal como están escritos y da el plazo tal como lo escribe la carta: no calcula la fecha final. Comprueba un IBAN por su suma de control y nunca lo corrige; si la suma de control no cuadra, te aconseja no pagar a esa cuenta. Si la suma de control cuadra, eso solo significa que no hay una errata en el número, no que la cuenta pertenezca a ese organismo. Una fecha que no existe, por ejemplo 31.02, se indica aparte. En español el modelo local puede añadir hasta tres frases «con palabras sencillas», que pueden estar equivocadas; no se le pregunta por una carta con señales de estafa o con una dirección que no es oficial. Después puedes preguntar cuánto pagar, hasta cuándo o qué hacer: Gloxi no repetirá la carta con otras palabras, sino que volverá a mostrar sus propias líneas sobre el dinero y el plazo. Esto explica lo que dice la carta; no es asesoramiento jurídico. El texto de la carta no se guarda en la conversación, y la respuesta no se pasa a un modelo en la nube. Explica texto pegado: un archivo o un escaneo de una carta no se lee de esta forma.

## ¿Cómo explica Gloxi una factura?

El panel vacío tiene un botón «Explícame esta factura»: pone en el campo de escritura la petición «Explícame esta factura con palabras sencillas: de qué es, cuánto hay que pagar y hasta cuándo. Este es su texto:», y tú pegas debajo el texto de la factura. También puedes pedir a Gloxi que lea el archivo de una factura (PDF, DOCX, ODT, una foto o un escaneo) de una carpeta permitida, o arrastrar el archivo a la ventana de Gloxi. En el panel lateral, el archivo se elige con el botón del clip. Quién emitió la factura, de qué es, cuánto hay que pagar y hasta cuándo, el programa lo toma de las líneas que lo dicen y lo muestra tal como está en el documento, en un bloque aparte «El programa encontró en el documento» con el consejo de comprobarlo con el original. No se adivina nada: si no hay tales líneas, o dos líneas dan importes distintos, el valor dice «no encontrado». Si algunas páginas escaneadas no se leyeron, el bloque dice cuántas. Para el texto pegado bajo el botón, el bloque solo aparece cuando se encuentran tanto el importe como la fecha límite, y solo cuando responde el modelo de este ordenador. Si el texto pegado bajo el botón tiene frases sobre un recargo por demora, se citan tal como están escritas. Gloxi no paga la factura.

## ¿Gloxi entiende los documentos PDF?

Sí. Gloxi puede leer un PDF de una carpeta permitida (al principio `~/Documents`) o un fichero que arrastraste a su ventana: entonces solo puede leer ese fichero y solo hasta que termine la conversación, y en el campo de escritura aparece una petición que tú envías o cambias. Se pueden arrastrar hasta tres ficheros a la vez. Solo se puede arrastrar a la ventana de Gloxi: el panel lateral no admite ficheros arrastrados. En el panel, pulse el botón del clip y elija el fichero, o cópielo en Archivos (Ctrl+C) y péguelo en el campo de escritura (Ctrl+V). En el campo aparece una petición con la ruta del fichero, que usted envía o cambia. Así Gloxi solo lee un fichero de una carpeta permitida. La lectura ocurre en este ordenador. Si el PDF tiene texto, el programa lo toma; las páginas que son solo una imagen (un escaneo) se reconocen, y entonces Gloxi recibe una nota de que el texto reconocido puede tener errores y de que conviene comprobar los importes, las fechas y los números de cuenta con el original. Los límites son: un tamaño de hasta 25 MB, las primeras 20 páginas, de las cuales se reconocen hasta 5 páginas escaneadas; si el PDF es más largo, solo se leen las primeras 20 páginas. Gloxi ve el principio del texto, hasta 5500 caracteres. Un PDF con contraseña o dañado no se puede leer. La búsqueda por contenido de documentos no busca en los PDF.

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

## ¿Cómo dicto un texto con la voz?

Puede dictar en la ventana de Gloxi o para cualquier otro programa. La voz se reconoce en este equipo, sin internet. El sonido de su voz no sale del equipo y no se guarda.

En la ventana de Gloxi, pulse el botón del micrófono junto al campo de escritura, o Ctrl+M, y diga una frase. Gloxi deja de escuchar cuando usted se calla, cuando pulsa el botón otra vez o al cabo de un minuto. El texto aparece en el campo de escritura, y lo envía usted. Si activa «Enviar el texto dictado al momento» en el menú «Tamaño y aspecto del panel», el texto se envía enseguida; de forma predeterminada está desactivado. Esc, mientras Gloxi escucha, descarta la frase.

Para dictar texto para otro programa, abra «Dictar texto», que está en el menú del icono de Gloxi en la lista de programas. Si aceptó la tecla que propuso GNOME, puede pulsar Super+Shift+D. La orden `gloxi-gtk --dictate` hace lo mismo. Se abre una ventana «Dictado» y empieza a escuchar. Cuando termine de hablar, pulse «Terminar» o la misma tecla otra vez. Si esa ventana está activa, el texto pasa solo al portapapeles: cierre la ventana y pulse Ctrl+V donde necesite el texto, o Ctrl+Mayús+V en un terminal. Si ya ha pasado a otra ventana, pulse «Copiar». «Cancelar» o Esc cierra la ventana, y la frase no se reconoce. «Dictar de nuevo» empieza otra frase.

Cuando todavía no están los modelos de reconocimiento, Gloxi pregunta primero si debe descargarlos, y no descarga nada sin su consentimiento. Si el idioma del sistema es catalán, gallego o vasco, la ventana avisa de que el reconocimiento de voz todavía no conoce su idioma.

## ¿Qué sabe hacer Gloxi? ¿En qué puedes ayudarme?

Gloxi es el asistente del sistema Vilna y funciona en tu ordenador. Entre otras cosas, puede:

- responder preguntas sobre el propio sistema: cómo activar algo, qué es Sandro, cómo volver atrás tras una mala actualización, cómo instalar un programa;
- trabajar con archivos en las carpetas permitidas (al principio `~/Documents`): buscar, leer, crear o cambiar un archivo; no puede borrar archivos;
- cambiar ajustes cuando se lo pides: tema oscuro, luz nocturna, volumen, no molestar, tamaño del texto;
- buscar, instalar, actualizar y quitar programas Flatpak, cada vez solo tras tu confirmación a través de Sandro;
- mostrar el estado de las copias de seguridad y lanzar una copia, y mostrar los estados guardados del sistema para volver atrás tras una actualización.

Gloxi hace cualquier acción de riesgo solo tras tu «sí» a través de Sandro. Algunas funciones se activan aparte en los ajustes de Gloxi: recordatorios, información del equipo, tiempo y noticias. Los datos en vivo de la red (tiempo, noticias) solo están disponibles cuando se activan y se permite la red; si no, Gloxi dice claramente que no hay datos.

## ¿Por qué el reloj muestra una hora incorrecta, sobre todo después de usar Windows?

Vilna toma la hora de internet por sí sola: de los servidores de hora de Netnod (Suecia), PTB (Alemania) y TimeNL (Países Bajos). Primero compruebe la zona horaria: Configuración, «Sistema», «Fecha y hora».

Si el equipo también tiene Windows, al pasar de un sistema al otro la hora puede quedar desplazada una o varias horas. Vilna guarda el reloj del equipo en hora universal (UTC) y Windows normalmente en hora local. Lo mejor es indicar a Windows que el reloj está en UTC: en Windows abra un símbolo del sistema como administrador y ejecute

```bat
reg add "HKLM\SYSTEM\CurrentControlSet\Control\TimeZoneInformation" /v RealTimeIsUniversal /d 1 /t REG_DWORD /f
```

y reinicie el equipo. Microsoft ha calificado este ajuste de no documentado y sin soporte, y todavía no lo hemos probado con Vilna. Para deshacerlo, ejecute la misma orden con 0 en lugar de 1. No recomendamos pasar Vilna a la hora local: puede fallar con el cambio al horario de verano.

## ¿Qué es la clave de recuperación del disco y cuándo la muestra el instalador?

Si durante la instalación se elige cifrar el disco («Cifrado, con clave de recuperación», «Cifrado, con un PIN en cada arranque» o «Cifrado con frase de contraseña»), antes de que empiece la instalación la pantalla de Sandro «Confirma la instalación» muestra la clave de recuperación: ocho grupos de ocho letras, separados por guiones. Si se elige «Sin cifrar», no hay clave.

La clave abre el disco cifrado si no se abre de otra manera. Cuando el chip TPM abre el disco, la clave hace falta tras un cambio del hardware o de Secure Boot; con un PIN en el arranque, también cuando se olvida el PIN; con una frase de contraseña, cuando se olvida. Sin esta clave, si el disco no se abre de otra manera, nadie puede recuperar sus archivos: ni usted ni Vilna. Nadie más tiene la clave, ni siquiera Vilna.

Puede copiar la clave a mano o hacerle una foto, guardarla como archivo en una memoria USB con «Guardar en una memoria USB» o mostrarla como código QR para la cámara de un teléfono con «Mostrar como código QR para un teléfono». Para un lector de pantalla está el botón «Leer la clave en voz alta». La clave no se envía a la red, a una impresora ni a la nube. La memoria solo puede ser un disco extraíble o USB, no aquel desde el que funciona el sistema live ni aquel en el que se instala Vilna; si hay más de una memoria, deje solo una. El archivo en la memoria tiene un nombre con las palabras recovery key y la extensión .txt. Guardar otra vez no sustituye el archivo anterior: el nuevo recibe un número en el nombre. Si la memoria se conectó después de hacer el plan, hay que sacarla antes de la instalación.

Este paso no se puede saltar mientras el disco se cifra: el botón de instalación solo está disponible cuando usted escribe dos grupos al azar de la clave y marca «He guardado la clave, y no solo en este ordenador». «Volver al plan» no instala nada; si luego vuelve a esta pantalla, la clave es la misma. La copia temporal de la clave que usa la propia instalación la sobrescribe y borra el instalador después.

## ¿Cómo firmo un documento en Ucrania con firma electrónica: Diia.Signature, firma cualificada, archivo de clave?

Se firma en una web desde el navegador, por ejemplo czo.gov.ua/sign o ca.diia.gov.ua/sign. Lo más sencillo es Diia.Signature: en la web elige «Дія.Підпис», escanea el código QR con la app Diia del móvil y confirma allí. Pueden usarla quienes tienen el documento de identidad ucraniano en tarjeta o un pasaporte biométrico. La firma en la nube de un banco o servicio es parecida: elige «Хмарний», tu proveedor y confirma en su app. Con un archivo de clave (Key-6.dat, .pfx, .jks) la web pide el archivo y su contraseña. Todavía no hemos probado estos métodos en Vilna. Las llaves físicas (tokens, tarjetas) necesitan programas adicionales y no están probadas en Vilna, así que no cuentes con ellas. Introduce el archivo y la contraseña solo en la web oficial; no se los des a Gloxi, que no firma documentos.

## ¿Cómo entro y firmo en España: Cl@ve, certificado digital FNMT, AutoFirma, DNIe?

Para identificarte, lo más sencillo es Cl@ve: Cl@ve Móvil (código QR y la app Cl@ve en el móvil) o Cl@ve Permanente, donde la sede los admita. Funciona en el navegador sin certificado en el ordenador. El certificado FNMT puede ser un archivo .p12 o .pfx, por ejemplo una copia desde la app móvil de la FNMT, y se añade a Firefox: Ajustes, «Privacidad y seguridad», «Ver certificados», «Sus certificados», «Importar». Para identificarte basta con esto, según las instrucciones de la Agencia Tributaria para Firefox en Linux. La firma con AutoFirma y el DNIe con lector no están probados en Vilna: no prometemos que funcionen. AutoFirma para Linux tiene un error conocido con el certificado del almacén de Firefox; a veces ayuda elegir directamente el archivo .p12. Si es urgente, ten otra vía. No envíes a nadie el archivo del certificado ni su contraseña, tampoco a Gloxi.

## ¿Qué es la cartera europea de identidad digital (EUDI Wallet) y puedo usarla desde el ordenador?

Es una app con la que una persona en la UE podrá identificarse y mostrar documentos. Usarla es voluntario. Cada país de la UE debía ofrecer una cartera antes de que acabara 2026, pero no todos han llegado: en España, en diciembre de 2026, aún no se había lanzado para todo el mundo. Las grandes empresas, como los bancos, tendrán que aceptarla aproximadamente desde finales de 2027. Desde el ordenador está pensada para usarse con el móvil: la web muestra un código QR, lo escaneas con la cartera y confirmas en el móvil. Vilna no tiene un programa de cartera propio y la identificación con cartera aún no se ha probado en Vilna.

## ¿Cómo veo otra vez las tarjetas de bienvenida del primer arranque?

Abra «Bienvenida» en la lista de programas. Son cuatro tarjetas cortas: dónde están los programas y archivos, cómo volver a un estado anterior del sistema y dónde pedir ayuda. Si las omitió, no vuelven a abrirse solas.

## ¿Cómo agrando el texto y el puntero: el interruptor «Grande y sencillo»?

Abra «Grande y sencillo» en la lista de programas y active el interruptor. El texto y el puntero se ven más grandes, hay más tiempo para el doble clic, una tecla mantenida se repite más tarde y más despacio, las barras de desplazamiento se ven siempre y los iconos de Archivos son más grandes. Al desactivarlo vuelven sus ajustes anteriores. Lo que usted cambie después de activarlo se queda así. El contraste alto, el magnificador y el lector de pantalla se activan aparte en los ajustes de accesibilidad.
