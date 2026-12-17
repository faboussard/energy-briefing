---
title: Comment se forme le prix du bitcoin : carnets d'ordres et spread
description: Carnet d'ordres, bid et ask, spread, liquidité, arbitrage et VWAP : pourquoi le bitcoin n'a pas un prix unique mais un prix propre à chaque plateforme.
category: bitcoin
order: 1
date: 2026-12-17
---
Le « cours du bitcoin » donne l'impression d'un prix unique, fixé quelque part. En réalité, le bitcoin s'échange en continu sur des dizaines de plateformes, et chacune produit son propre prix à partir des ordres de ses clients. Comprendre ce mécanisme aide à lire un graphique, un écart de prix ou une statistique de volume.

## Pas un prix, mais des carnets d'ordres

Sur une plateforme d'échange comme Kraken, Coinbase ou Bitstamp, le prix naît d'un outil central : le carnet d'ordres. C'est la liste de toutes les intentions d'achat et de vente en attente, classées par prix.

Deux grands types d'ordres l'alimentent :

- **L'ordre à cours limité** fixe un prix maximal à l'achat ou minimal à la vente. S'il ne trouve pas de contrepartie immédiate, il reste inscrit dans le carnet et attend.
- **L'ordre au marché** demande une exécution immédiate, au meilleur prix disponible. Il ne reste jamais dans le carnet : il consomme les ordres à cours limité déjà présents.

Le carnet a donc deux côtés. Côté achat, les ordres sont classés du prix le plus élevé au plus bas. Côté vente, du prix le plus bas au plus élevé. Le prix ne se « décide » pas : il résulte de la rencontre entre ces deux listes.

## Bid, ask et écart achat-vente

Deux prix résument l'état du carnet à un instant donné :

- **Le meilleur prix acheteur (bid)** : le prix le plus élevé qu'un acheteur accepte de payer.
- **Le meilleur prix vendeur (ask)** : le prix le plus bas auquel un vendeur accepte de céder.

L'ask est toujours supérieur au bid : sinon, les deux ordres se seraient déjà rencontrés. La différence entre les deux s'appelle l'écart achat-vente, ou spread.

Pour comparer des marchés, ce spread s'exprime en points de base (1 point de base = 0,01 %), en rapportant l'écart au prix moyen entre bid et ask.

Exemple illustratif, avec des chiffres choisis pour la lisibilité :

| Élément | Valeur |
| --- | --- |
| Meilleur prix acheteur (bid) | 50 000 € |
| Meilleur prix vendeur (ask) | 50 005 € |
| Écart | 5 € |
| Prix moyen | 50 002,50 € |
| Spread | environ 1 point de base |

Un spread faible signale un marché actif, où acheteurs et vendeurs sont nombreux et proches. Un spread qui s'élargit traduit souvent une incertitude, un marché plus calme ou un moment de tension.

## Profondeur et liquidité

Le spread ne dit pas tout. Il ne concerne que les meilleurs prix, souvent associés à de petites quantités. La **profondeur** du carnet mesure la quantité disponible à chaque niveau de prix, au-delà du premier.

Un carnet profond peut absorber un gros ordre au marché sans que le prix bouge beaucoup. Un carnet peu profond, à l'inverse, oblige l'ordre à « remonter » plusieurs niveaux de prix : l'acheteur paie alors en moyenne plus cher que l'ask initial. On parle de glissement de prix.

La liquidité d'un marché combine ces deux dimensions : un spread serré et une profondeur importante. Elle varie selon la plateforme, la paire échangée et l'heure de la journée.

## Quand une transaction a-t-elle lieu ?

Une transaction se produit quand un ordre entrant rencontre un ordre déjà inscrit dans le carnet. Par exemple, un ordre d'achat au marché s'exécute contre les ordres de vente au meilleur ask.

Le « dernier prix » affiché par une plateforme est celui de la dernière transaction. Il se situe au bid ou à l'ask, selon que l'initiative venait d'un vendeur ou d'un acheteur. Il oscille donc souvent entre ces deux bornes, même quand rien ne change vraiment sur le marché.

## Pourquoi les prix diffèrent entre plateformes

Chaque plateforme a son propre carnet, ses propres clients et sa propre liquidité. À un instant donné, le bitcoin ne s'échange donc pas exactement au même prix chez Kraken, Coinbase et Bitstamp.

Plusieurs facteurs expliquent ces écarts :

- la composition de la clientèle et les volumes échangés ;
- les frais de transaction propres à chaque plateforme ;
- les délais et coûts de transfert de fonds d'une plateforme à l'autre ;
- la monnaie de cotation.

Sur ce dernier point, les paires principales sont **BTC-EUR** et **BTC-USD**. Un prix en euros et un prix en dollars ne se comparent qu'après conversion au taux de change du moment, ce qui ajoute une source d'écart.

Ces différences restent en général faibles, grâce à l'**arbitrage**. Quand le bitcoin est moins cher sur une plateforme, des opérateurs y achètent et revendent sur une autre. Ces achats font monter le prix bas, ces ventes font baisser le prix haut, et l'écart se referme. Il ne disparaît pas totalement : les frais et les délais fixent un seuil en dessous duquel l'arbitrage ne rapporte plus.

## VWAP : un prix moyen qui tient compte des volumes

Pour résumer une période, la simple moyenne des prix est trompeuse : une transaction minuscule pèserait autant qu'une transaction cent fois plus grosse. Le **prix moyen pondéré par les volumes**, ou VWAP (Volume-Weighted Average Price), corrige ce biais.

Le calcul : la somme des montants échangés (prix multiplié par quantité) divisée par la quantité totale. Le VWAP reflète ainsi le prix auquel les bitcoins ont réellement changé de mains sur la période. C'est aussi une référence courante pour juger de la qualité d'exécution d'un ordre.

## Cours quotidien et prix de plateforme

Il faut enfin distinguer deux natures de prix. Le **prix d'une plateforme** correspond aux transactions réellement exécutées dans son carnet. Le **cours quotidien d'un agrégateur** est une valeur calculée à partir de nombreuses plateformes, selon une méthode propre à chaque fournisseur. Il sert de référence pour suivre une tendance sur des mois ou des années, mais personne n'a nécessairement échangé à ce prix exact.

## Ce que montre le site

[La rubrique Bitcoin](/#bitcoin) de Point Marché repose sur ces deux sources. Le cours quotidien d'un agrégateur donne l'historique. En parallèle, le site reçoit en direct chaque transaction de trois plateformes : Kraken, Coinbase et Bitstamp.

À partir de ce flux, il affiche :

- le **VWAP par tranche de 5 minutes**, qui lisse le bruit des transactions isolées ;
- l'**écart achat-vente de Kraken**, en points de base, pour suivre la liquidité ;
- l'**écart de prix entre plateformes**, qui montre l'arbitrage à l'œuvre.

Ces indicateurs décrivent le fonctionnement du marché, pas sa direction future. Le bitcoin reste un actif très volatil, dont le prix peut varier fortement en peu de temps. Pour les facteurs de fond qui l'influencent, voir [les moteurs du cours](/blog/bitcoin-halving-etf-moteurs-du-cours).

## À retenir

- Le bitcoin n'a pas un prix unique : chaque plateforme produit le sien à partir de son carnet d'ordres.
- Le spread, écart entre meilleur prix vendeur et meilleur prix acheteur, se mesure en points de base (1 point de base = 0,01 %).
- La liquidité combine un spread serré et une profondeur suffisante pour absorber de gros ordres.
- L'arbitrage maintient les prix des plateformes proches, sans les rendre parfaitement identiques.
- Le VWAP pondère chaque prix par le volume échangé et reflète mieux le prix réellement pratiqué.
