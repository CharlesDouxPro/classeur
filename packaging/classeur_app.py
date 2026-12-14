"""Point d'entrée de l'appli installée (PyInstaller a besoin d'un script, pas d'un point d'entrée)."""

import multiprocessing

from classeur.app.window import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # Windows : un sous-processus relancé ne rouvre pas la fenêtre
    main()
