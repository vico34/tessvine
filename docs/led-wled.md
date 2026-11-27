# Signalisation par zone avec WLED

1. Dans WLED, créez un segment par casier ou étagère selon les indices des LED du ruban. Vérifiez que Home Assistant expose un `light.*` distinct par segment. Sur un ruban à plusieurs segments, laissez le contrôleur et l’entité principale du ruban allumés : le script n’actionne que le segment sélectionné. Commandez celui-ci depuis Home Assistant pour confirmer qu’il n’allume pas tout le ruban.
2. Créez un script dédié dans Home Assistant (**Paramètres → Automatisations et scènes → Scripts**). Dans l’éditeur YAML du script, collez l’exemple ci-dessous et remplacez toutes les occurrences de `light.wled_etagere_1` par votre segment. Choisissez un `scene_id` différent pour chaque script si vous équipez plusieurs zones.
3. Exécutez le script dans Home Assistant en partant d’un segment allumé puis éteint. Vérifiez que la bonne zone clignote et retrouve son état initial. Ajoutez ce `script.*` à la liste `led_entities` autorisée du module complémentaire Tessvine et redémarrez-le. Dans **Plan de cave → Configurer les LED**, choisissez le script pour cette étagère, pas l’entité principale du ruban.

```yaml
alias: Tessvine — signaler étagère 1
mode: single
sequence:
  - action: scene.create
    data:
      scene_id: tessvine_led_etagere_1_avant
      snapshot_entities:
        - light.wled_etagere_1
  - repeat:
      count: 3
      sequence:
        - action: light.turn_off
          continue_on_error: true
          target:
            entity_id: light.wled_etagere_1
          data:
            transition: 0
        - delay:
            milliseconds: 650
        - action: light.turn_on
          continue_on_error: true
          target:
            entity_id: light.wled_etagere_1
          data:
            brightness_pct: 45
            transition: 0
        - delay:
            milliseconds: 650
  - action: scene.turn_on
    target:
      entity_id: scene.tessvine_led_etagere_1_avant
```

Le clignotement dure environ quatre secondes. N’arrêtez pas le script en cours d’exécution : la restauration de l’état est sa dernière action. Tessvine confirme l’envoi de la commande, pas le résultat physique du script. Un ruban non segmenté s’utilise comme une seule zone.
