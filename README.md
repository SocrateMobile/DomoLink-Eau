# DomoLink Eau — Télérelève Eau Potable & Qualité ARS (Home Assistant)

Intégration unifiée pour Home Assistant dédiée au suivi de votre **consommation d'eau potable** et à la **qualité sanitaire officielle ARS** en France, avec **détection automatique du prestataire par Code Postal** lors de l'installation.

---

## Prestataires & Modes Supportés

| Prestataire / Mode | Zone / Portail | Fonctions |
| :--- | :--- | :--- |
| **SEDIF — L'Eau d'Île-de-France (Franciliane)** | `connexion.leaudiledefrance.fr` (ex. **95880 Enghien-les-Bains**, 133 communes IDF) | Télérelève index $\text{m}^3$, conso jour/mois/année, historique Dashboard Énergie, alerte fuite + Qualité ARS |
| **Veolia Eau France** | `eau.veolia.fr` | Télérelève index $\text{m}^3$, conso jour/mois/année, historique Dashboard Énergie, alerte fuite + Qualité ARS |
| **Suez — Tout Sur Mon Eau** | `toutsurmoneau.fr` | Auto-détection `id_PDS`, télérelève index $\text{m}^3$, historique Dashboard Énergie, alerte fuite + Qualité ARS |
| **Saur** | `mon-espace.saurclient.fr` (`apib2c.azure.saurclient.fr`) | Télérelève hebdo/mensuelle, index $\text{m}^3$, alerte fuite + Qualité ARS |
| **Qualité ARS seule / Compteur local** | Toutes les 35 000 communes de France (régies municipales…) | Analyses sanitaires officielles ARS (Hub'Eau : dureté `°f`, pH, chlore, nitrates, conformité) + capteur index local optionnel |

---

## Installation Guidée par Code Postal

1. Ajoutez le dépôt personnalisé `https://github.com/SocrateMobile/DomoLink-Eau` dans **HACS > Intégrations** (catégorie *Intégration*), téléchargez et redémarrez Home Assistant.
2. Allez dans **Paramètres > Appareils et services > + Ajouter une intégration > DomoLink Eau**.
3. Saisissez votre **code postal** *(ex. `95880`)* : l'intégration identifie automatiquement votre commune et votre distributeur officiel via `geo.api.gouv.fr` + **Hub'Eau**, puis ouvre le formulaire adapté à votre prestataire.

> **Remarque télérelève** : les compteurs d'eau intelligents français remontent généralement leurs index avec un délai technique de **24 à 72 heures (J-1 à J-3)**.

---

## Tableau de Bord Énergie & Carte Lovelace

- Le bouton **Importer Historique (Dashboard Énergie)** (ou la synchronisation automatique) injecte vos relevés passés dans **deux statistiques externes long terme** Home Assistant :
  - **Volume (`m³`)** : `domolink_eau:<prestataire>_<commune>_<contrat>_water_index` (à sélectionner dans **Paramètres > Tableaux de bord > Énergie > Eau > Ajouter une source d'eau**, plutôt que `Consommation Eau du Mois` ou `Consommation Eau Journalière`).
  - **Coût (`EUR`)** : `domolink_eau:<prestataire>_<commune>_<contrat>_water_cost` (à sélectionner dans **Utiliser une entité de suivi des coûts totaux** lorsque vous utilisez la statistique externe de volume, car Home Assistant grise le tarif statique sur les statistiques externes).
- Carte Lovelace incluse :
```yaml
type: custom:domolink-eau-card
title: Consommation Eau
```

## Licence

MIT — © SocrateMobile
