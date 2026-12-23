# A mascot with no model

Eight expressions drawn as SVG, turned into sprites and loops on this machine:

```sh
pixel-forge moods examples/dragon out/dragon --size 64x64 --colors 14
pixel-forge move out/dragon/bored.png out/dragon/bored --motion idle
pixel-forge move out/dragon/happy.png out/dragon/happy --motion happy --eyes none
pixel-forge move out/dragon/asleep.png out/dragon/asleep --motion sleep --eyes none
```

`--eyes none` keeps the expression that is drawn; without it `move` finds the eyes and closes
them itself.
