---
title: Endur : le logiciel au cœur des salles de marché de l'énergie
description: Endur n'est pas un marché mais un logiciel ETRM. Saisie des deals, risques, valorisation, règlement : comment il sert les salles de marché de l'énergie.
category: energie
order: 1
date: 2026-12-17
---
On entend parfois parler du « marché Endur ». C'est une confusion compréhensible, mais Endur n'est pas un marché : c'est un logiciel. Il appartient à la famille des ETRM, les outils qui enregistrent, suivent et contrôlent les transactions des acteurs de l'énergie, de la signature d'un contrat jusqu'à son paiement.

## Un logiciel, pas une place de marché

Endur est un progiciel édité aujourd'hui par ION, qui a racheté son éditeur historique, OpenLink. On ne « traite » pas sur Endur comme on traite sur une bourse. Les prix ne s'y forment pas, et aucun acheteur n'y rencontre un vendeur.

Les transactions se concluent ailleurs : sur une bourse comme EEX, sur une plateforme de courtage, par téléphone avec une contrepartie. Endur intervient ensuite. Il enregistre l'opération, la valorise, mesure les risques qu'elle crée et organise son exécution physique et financière.

Pour comprendre ce que l'on y saisit, il est utile de connaître les produits eux-mêmes. Notre article sur les [contrats forward et futures](/blog/contrats-forward-futures-electricite) les présente en détail.

## Qu'est-ce qu'un ETRM ?

ETRM signifie *Energy Trading and Risk Management* : gestion du négoce et des risques dans l'énergie. Un ETRM répond à une question simple en apparence : « Qu'avons-nous acheté et vendu, que cela vaut-il aujourd'hui, et que risquons-nous ? »

La réponse est difficile, car l'énergie combine plusieurs contraintes :

- des produits très variés : électricité, gaz, pétrole, charbon, quotas de CO2, certificats ;
- des livraisons physiques, avec des volumes heure par heure ou au quart d'heure ;
- des contrats à terme qui courent sur des mois ou des années ;
- des obligations réglementaires de déclaration et de traçabilité.

Un tableur ne suffit plus dès que le portefeuille dépasse quelques dizaines de contrats. L'ETRM sert de référentiel unique, partagé par toutes les équipes.

## Le cycle de vie d'une transaction

Dans une salle de marché, on distingue trois grandes fonctions. Chacune utilise l'ETRM à sa manière.

### Front office : la saisie du deal

Le trader conclut une opération, par exemple l'achat d'un bloc d'électricité en base pour un trimestre futur. Il la saisit dans l'outil, ou elle y arrive automatiquement depuis la bourse ou la plateforme de courtage. Le « deal » contient la contrepartie, le produit, le volume, le prix, la période et le lieu de livraison.

Dès cet instant, le trader voit l'effet de l'opération sur sa position : est-il désormais acheteur ou vendeur net sur cette période ?

### Middle office : le contrôle des risques

Le middle office vérifie que le deal est correct, puis mesure les risques du portefeuille. Ses principaux outils :

- **Les positions** : volumes nets achetés ou vendus, par produit, par zone et par période.
- **La valorisation *mark-to-market*** : chaque contrat est réévalué au prix de marché du jour. Le gain ou la perte latente apparaît ainsi quotidiennement.
- **La VaR** (*Value at Risk*) : une estimation de la perte que le portefeuille ne devrait pas dépasser, avec une probabilité donnée, sur un horizon donné.
- **Les limites** : plafonds de position, de perte ou de VaR fixés par la direction. L'outil signale les dépassements.
- **Le risque de crédit** : l'exposition à chaque contrepartie, c'est-à-dire ce que l'on perdrait si elle faisait défaut.

### Back office : l'exécution et le règlement

Le back office transforme le deal en flux réels :

- **Confirmations** : échange avec la contrepartie pour vérifier que les deux parties ont enregistré les mêmes termes.
- **Nominations et *scheduling*** : pour les produits physiques, déclaration des volumes à livrer aux gestionnaires de réseau, selon des calendriers stricts.
- **Facturation** : calcul des montants dus à partir des volumes réellement livrés.
- **Règlement** : suivi des paiements reçus et émis, rapprochement avec la comptabilité.

Un même enregistrement traverse ces trois étapes. C'est l'intérêt majeur d'un ETRM : éviter les ressaisies et les écarts entre services.

## Les données de marché : les courbes forward

Pour valoriser un portefeuille, l'outil a besoin de prix. Pas seulement ceux du jour : ceux de chaque période de livraison future. On les organise en **courbes forward**, qui associent à chaque échéance (mois, trimestre, année) un prix de marché.

Ces courbes sont alimentées chaque jour par les cotations de clôture des bourses, les prix des courtiers ou des modèles internes pour les échéances peu échangées. Elles sont ensuite découpées en profils plus fins : un prix annuel doit par exemple être réparti entre heures pleines et heures creuses, jours ouvrés et week-ends.

Le prix au comptant de la veille, comme les prix day-ahead que vous retrouvez dans [la rubrique Énergie](/#energie), sert aussi de référence pour les contrats indexés sur le spot. La qualité de ces données conditionne toute la chaîne : une courbe erronée fausse la valorisation, la VaR et les limites.

## Pourquoi ces outils sont complexes à déployer

Un projet Endur se compte souvent en mois, parfois en années. Plusieurs raisons l'expliquent.

- **Le paramétrage** : chaque entreprise doit décrire ses produits, ses contreparties, ses zones de livraison, ses calendriers et ses règles comptables.
- **Les interfaces** : l'outil échange avec les bourses, les plateformes de courtage, les gestionnaires de réseau, la comptabilité et les fournisseurs de données.
- **Les développements spécifiques** : le logiciel permet d'ajouter des scripts propres à l'entreprise. Ils apportent de la souplesse, mais doivent être maintenus à chaque montée de version.
- **La reprise de l'existant** : les contrats en cours doivent être migrés sans erreur, car ils seront valorisés dès le premier jour.
- **Les tests** : un écart de valorisation ou une nomination manquée a des conséquences financières directes.

C'est pourquoi l'écosystème compte de nombreux consultants spécialisés, et pourquoi la maîtrise de ces outils est une compétence recherchée.

## Qui utilise Endur au quotidien ?

L'outil est utilisé par les producteurs et fournisseurs d'énergie, les négociants, certains grands consommateurs industriels et des institutions financières actives sur les matières premières. Les métiers concernés sont nombreux :

| Métier | Usage principal |
| --- | --- |
| Trader | Saisie des deals, suivi de position |
| Analyste risques | Valorisation, VaR, limites |
| Analyste crédit | Exposition par contrepartie |
| Opérateur back office | Confirmations, nominations, facturation |
| Contrôleur financier | Résultats, rapprochements comptables |
| Consultant ou développeur ETRM | Paramétrage, interfaces, évolutions |

D'autres ETRM existent, avec des positionnements différents selon la taille des acteurs, les produits traités ou le mode d'hébergement. On peut citer Allegro, Triple Point, Brady ou Molecule. Le choix dépend du périmètre métier, du budget et de l'organisation de chaque entreprise.

## À retenir

- Endur n'est pas un marché mais un logiciel ETRM, édité aujourd'hui par ION et historiquement par OpenLink.
- Il suit une transaction tout au long de sa vie : saisie en front office, contrôle des risques en middle office, exécution et règlement en back office.
- La valorisation *mark-to-market*, la VaR et les limites reposent sur des courbes forward mises à jour chaque jour.
- Son déploiement est long, car il exige un paramétrage fin, de nombreuses interfaces et des tests rigoureux.
