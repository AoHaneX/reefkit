# Composants tiers

Le code de ReefKit est distribué sous licence MIT ; son logo, les mascottes des applications, ses icônes et son fond
sont réservés (voir [`LICENSE`](LICENSE), livré sous le nom `LICENSE.txt` à côté de `ReefKit.exe`).

La version Windows autonome de ReefKit (installeur et archive portable) redistribue les composants ci-dessous,
chacun sous sa propre licence. Leurs textes complets sont livrés dans le dossier `licenses\` de l'application
installée ou décompressée ; `scripts\build_windows.ps1` le construit à partir des paquets réellement embarqués
(`packaging\collect_licenses.py`).

| Composant | Version | Licence | Emplacement dans la build | Texte complet |
|---|---|---|---|---|
| Qt (QtCore, QtGui, QtWidgets, QtNetwork, greffons et traductions) | 6.12.0 | GNU LGPL v3 | `_internal\PySide6\Qt6*.dll`, `plugins\`, `translations\` | `licenses\LGPL-3.0.txt`, `licenses\GPL-3.0.txt` |
| PySide6-Essentials, Shiboken6 | 6.12.0 | GNU LGPL v3 | `_internal\PySide6\`, `_internal\shiboken6\` | `licenses\LGPL-3.0.txt`, `licenses\GPL-3.0.txt` |
| packaging | 26.3 | Apache 2.0 ou BSD 2 clauses, au choix | `_internal\base_library.zip` et archive Python de `ReefKit.exe` | `licenses\packaging-LICENSE*.txt` |
| Python (interpréteur et bibliothèque standard), avec bzip2, libffi, OpenSSL 3, expat, mpdecimal, zlib… | 3.13 | PSF License Version 2, plus les licences de ces composants | `_internal\python313.dll`, `*.pyd`, `base_library.zip` | `licenses\Python-LICENSE.txt` |
| Chargeur de PyInstaller (bootloader) | 6.22.3 | GPL v2 ou ultérieure, avec exception autorisant la distribution de programmes construits | `ReefKit.exe` | `licenses\PyInstaller-COPYING.txt` |
| Police Chakra Petch Bold | — | SIL Open Font License 1.1 | `_internal\reefkit_launcher\assets\fonts\` | `licenses\ChakraPetch-OFL.txt` |
| Microsoft Visual C++ Runtime | 14.x | Microsoft Distributable Code (termes de licence de Visual Studio) | `_internal\VCRUNTIME140*.dll`, `_internal\PySide6\MSVCP140*.dll` | Conditions rappelées dans `licenses\Python-LICENSE.txt` |

Qt et PySide6 sont liés dynamiquement (DLL distinctes dans `_internal\`) : ils peuvent être remplacés par une autre
version compatible, comme le permet la LGPL v3. Leur code source est disponible sur https://download.qt.io et
https://code.qt.io/cgit/pyside/pyside-setup.git.

Les versions correspondent à `packaging\requirements-build.txt`. Ce tableau est à mettre à jour avec ce fichier.
