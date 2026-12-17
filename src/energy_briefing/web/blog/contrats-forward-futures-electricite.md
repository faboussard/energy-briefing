---
title: Contrats forward et futures : acheter l'électricité à l'avance
description: Spot, forward, futures : comment les acteurs de l'énergie fixent aujourd'hui le prix de l'électricité qu'ils consommeront demain, exemple chiffré à l'appui.
category: energie
order: 2
date: 2026-12-17
---
Un industriel sait souvent combien d'électricité il consommera l'an prochain, mais pas à quel prix. Les marchés à terme lui permettent de fixer ce prix dès aujourd'hui. Forward et futures en sont les deux grandes familles : proches dans leur logique, elles diffèrent par leur fonctionnement et leurs risques.

## Marché spot et marché à terme

Sur le **marché spot**, on échange de l'électricité livrée très bientôt. Sa pièce maîtresse en Europe est le marché **day-ahead** : une enchère quotidienne, organisée chaque jour vers midi, qui fixe les prix de chaque créneau du lendemain. Depuis l'automne 2025, ces créneaux sont des quarts d'heure. Vous retrouvez ces prix pour la France et l'Allemagne dans [la rubrique Énergie](/#energie).

Le spot est indispensable, mais il est volatil. D'un jour à l'autre, le prix peut fortement varier selon la météo, la disponibilité des centrales ou la demande. Un acteur qui achèterait toute son électricité au spot subirait cette volatilité de plein fouet.

Le **marché à terme** répond à ce problème. On y fixe aujourd'hui le prix d'une électricité livrée plus tard : le mois prochain, le trimestre suivant ou l'année d'après. Deux types de contrats coexistent : les forwards et les futures.

## Forward : un contrat sur mesure, de gré à gré

Un **forward** est un contrat conclu directement entre deux parties, sans passer par une bourse. On parle de marché de gré à gré, ou OTC (*over-the-counter*). Il est souvent négocié par l'intermédiaire de courtiers.

Ses atouts :

- **La souplesse** : volume, période, profil de livraison et conditions peuvent être adaptés aux besoins précis des parties.
- **La simplicité de trésorerie** : en général, aucun versement n'intervient avant la livraison.

Sa principale faiblesse est le **risque de contrepartie**. Si l'autre partie fait défaut avant ou pendant la livraison, il faut retrouver de l'électricité ailleurs, peut-être à un prix bien moins favorable. Pour le limiter, les acteurs signent des contrats-cadres, demandent des garanties et suivent de près leur exposition à chaque contrepartie.

## Futures : un contrat standardisé, en bourse

Un **future** porte sur le même principe, mais il s'échange sur une bourse. En Europe, les futures sur l'électricité française et allemande se négocient principalement sur **EEX** (European Energy Exchange).

Trois différences majeures avec le forward :

- **La standardisation** : la bourse définit les produits (période, volume, profil). Tout le monde échange le même contrat, ce qui facilite l'achat et la revente.
- **La chambre de compensation** : elle s'interpose entre l'acheteur et le vendeur et garantit la bonne fin des opérations. Pour EEX, ce rôle revient à European Commodity Clearing (ECC). Le risque de contrepartie est ainsi fortement réduit.
- **Les appels de marge** : en contrepartie de cette garantie, chaque participant dépose un dépôt initial. Puis, chaque jour, les gains et pertes latents sont réglés en fonction du prix de clôture. Une position perdante exige donc des versements immédiats, ce qui peut peser lourd sur la trésorerie quand les prix bougent fortement.

La plupart des futures électricité d'EEX se dénouent financièrement : à l'échéance, on règle l'écart entre le prix du contrat et la moyenne des prix spot de la période. L'électricité elle-même est achetée au spot, à côté.

## Les produits standard

Les contrats à terme se décrivent par deux caractéristiques : le profil et la période.

| Caractéristique | Produit | Signification |
| --- | --- | --- |
| Profil | Base (*baseload*) | Même puissance à toutes les heures de la période |
| Profil | Pointe (*peak*) | Heures de 8 h à 20 h, du lundi au vendredi |
| Période | Mois | Livraison sur un mois calendaire |
| Période | Trimestre | Livraison sur trois mois (Q1 à Q4) |
| Période | Année calendaire | Livraison du 1er janvier au 31 décembre, notée « Cal » |

Un « Cal-28 base » désigne ainsi un contrat livré à puissance constante sur toute l'année 2028. Ces produits se combinent : un acteur peut acheter une base annuelle, puis compléter avec des produits de pointe ou des mois précis pour se rapprocher de sa consommation réelle.

## Exemple : un industriel couvre ses achats

Prenons un exemple illustratif, aux chiffres volontairement simples et sans lien avec les prix réels.

Un industriel consomme en continu 10 MW, toute l'année 2027. Cela représente 10 MW × 8 760 heures, soit **87 600 MWh**. Il achète un future Cal-27 base de 10 MW à **80 €/MWh**. Son coût est alors fixé à 87 600 × 80 = **7 008 000 €**.

Voyons deux scénarios pour la moyenne des prix spot en 2027 :

| Scénario | Achat au spot | Résultat du future | Coût net |
| --- | --- | --- | --- |
| Spot moyen à 100 €/MWh | 8 760 000 € | gain de 1 752 000 € | 7 008 000 € |
| Spot moyen à 60 €/MWh | 5 256 000 € | perte de 1 752 000 € | 7 008 000 € |

Dans les deux cas, le coût net est identique. C'est le principe de la couverture : l'industriel renonce à profiter d'une baisse pour se protéger d'une hausse. Il gagne en visibilité budgétaire, pas en économies garanties.

Dans la réalité, la couverture est rarement parfaite. La consommation varie selon les heures et les saisons, et le prix payé au spot peut différer de la moyenne de référence. Ce sont précisément ces écarts que suivent les équipes de risques, souvent à l'aide d'un logiciel spécialisé comme [Endur](/blog/endur-logiciel-salles-de-marche-energie).

## Prix à terme et prix spot attendu

Le prix d'un contrat à terme reflète ce que les participants pensent, collectivement, du prix spot futur. Il intègre de nombreux éléments : prix attendus du gaz et du CO2, disponibilité prévue des centrales, niveau des réserves hydrauliques, évolution de la demande, développement des énergies renouvelables.

Il contient aussi une **prime de risque**. Les consommateurs qui veulent se couvrir peuvent accepter de payer un peu plus que le prix spot qu'ils anticipent, pour obtenir de la certitude. Inversement, les producteurs peuvent accepter un peu moins pour sécuriser leurs revenus. Le prix à terme résulte de l'équilibre entre ces besoins.

## Ce qu'un prix à terme n'est pas

Un prix à terme n'est **pas une prévision certaine**. C'est le prix auquel acheteurs et vendeurs acceptent de s'engager aujourd'hui, compte tenu de l'information disponible. Il change chaque jour, à mesure que cette information évolue.

Le prix spot réalisé peut donc s'en écarter nettement, dans un sens comme dans l'autre. Une vague de froid, une panne de centrale ou un été très ensoleillé suffisent à modifier l'équilibre. Le prix à terme ne dit pas ce qui va se passer : il dit ce que coûte, aujourd'hui, la certitude.

## À retenir

- Le day-ahead fixe chaque jour les prix du lendemain ; les marchés à terme fixent aujourd'hui le prix d'une livraison future.
- Un forward est un contrat sur mesure de gré à gré, exposé au risque de contrepartie.
- Un future est standardisé, échangé en bourse (EEX pour la France et l'Allemagne) et garanti par une chambre de compensation, en échange d'appels de marge.
- Se couvrir à terme apporte de la visibilité, pas la garantie de payer moins cher.
- Un prix à terme reflète les attentes du marché et une prime de risque : ce n'est pas une prévision.
