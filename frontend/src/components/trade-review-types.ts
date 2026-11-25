export type TradeGroupLegReference = {
  legId: string;
  label: string;
  status: 'linked' | 'shared' | 'unlinked' | 'missing';
};

export type GroupSelectionIntent = { groupId: string; selected: boolean };
export type LotSelectionIntent = {
  groupId: string;
  brokerLotId: string;
  selected: boolean;
};
