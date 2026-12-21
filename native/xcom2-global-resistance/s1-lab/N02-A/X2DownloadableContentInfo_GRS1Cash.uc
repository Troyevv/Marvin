class X2DownloadableContentInfo_GRS1Cash extends X2DownloadableContentInfo;

// Cold-load observation only. No submit, no monthly event, no resource changes.
static event OnLoadedSavedGameToStrategy()
{
    class'GRS1Monthly'.static.Observe(none,none,none,'S1ColdLoad',none);
}
