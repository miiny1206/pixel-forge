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

## In parts

`puppet.svg` is the same dragon as a paper doll, each part in its own `<g data-part>`:

```sh
pixel-forge puppet examples/dragon/puppet.svg out/puppet --colors 20
pixel-forge puppet examples/dragon/puppet.svg out/king --colors 20 --motion idle --wear hat=crown
```

It looks about, throws its arms up, sobs and dozes off, because its parts really move; the eight
flat pictures above can only be squeezed and lifted.
