import ast
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


MODS = Path(__file__).resolve().parents[1] / "mods"
CAREERS = MODS / "x4_living_careers" / "md"


class LivingCareersTests(unittest.TestCase):
    def setUp(self):
        self.md = ET.parse(CAREERS / "LivingCareers.xml")
        self.ui = ET.parse(CAREERS / "npc_factionrepresentative.xml")
        self.probe = ET.parse(MODS / "x4_living_careers_probe" / "md" / "LivingCareersProbe.xml")

    def library(self, name):
        return self.md.find(f".//library[@name='{name}']/actions")

    def exact(self, element, variable):
        return element.find(f".//set_value[@name='{variable}']").get("exact")

    def test_connections_resolve_and_enlistment_is_not_a_toggle(self):
        cues = {f"md.LivingCareers.{cue.get('name')}" for cue in self.md.iter('cue')
                if cue.find('./conditions/event_cue_signalled') is not None}
        for source in (self.ui, self.probe):
            self.assertEqual({signal.get('cue') for signal in source.iter('signal_cue_instantly')}, cues)
        for node in self.md.iter("run_actions"):
            lib = self.md.find(f".//library[@name='{node.get('ref')}']")
            self.assertIsNotNone(lib)
            args = {p.get("name") for p in node.iter("param")}
            defaults = {p.get("name"): p.get("default") for p in lib.findall("./params/param")}
            self.assertTrue(args <= defaults.keys())
            self.assertTrue(all(v is not None or k in args for k, v in defaults.items()))
        join = self.md.find(".//cue[@name='Toggle']")
        self.assertIsNone(join.find(".//run_actions[@ref='Release']"))
        check = self.md.find(".//cue[@name='Personnel']//check_value").get("value")
        for guard in ("$Active", "event.param.{2} == $Contract", "owner == $Employer"):
            self.assertIn(guard, check)

    def test_dialog_and_translation_integrity(self):
        choices = {n.get("section") for n in self.ui.iter() if n.get("section")}
        sections = {n.get("value").split("'")[1] for n in self.ui.iter("do_elseif")
                    if n.get("value").startswith("event.param ==")}
        self.assertEqual(choices, sections)
        self.assertGreaterEqual(len(sections), 10)
        translations = []
        for lang in ("007", "044"):
            xml = ET.parse(CAREERS.parent / "t" / f"0001-L{lang}.xml")
            rows = xml.findall("./page[@id='1950311']/t")
            keys = {row.get("id"): row.text.count("%s") for row in rows}
            self.assertEqual(len(keys), len(rows))
            translations.append(keys)
        self.assertEqual(*translations)
        for tree in (self.md, self.ui):
            ids = set(re.findall(r"\{1950311,(\d+)\}", ET.tostring(tree.getroot(), encoding="unicode")))
            self.assertLessEqual(ids, translations[0].keys())

    def test_migration_and_restoration_do_not_pay_or_reset_the_dossier(self):
        patch = self.md.find(".//cue[@name='Service']/patch[@sinceversion='3']")
        self.assertEqual(patch.find("do_if").get("value"), "not $Schema?")
        self.assertIsNotNone(patch.find(".//remove_value[@name='$NextPay']"))
        self.assertIsNone(patch.find(".//run_actions[@ref='Credit']"))
        restore = self.md.find(".//cue[@name='Restore']")
        self.assertIsNotNone(restore.find(".//remove_value[@name='$SampleShip']"))
        self.assertIsNone(restore.find(".//run_actions"))
        self.assertIsNone(self.library("Release").find(".//remove_value[@name='Service.$Files']"))
        self.assertIn("Service.$Employer", self.exact(self.library("Sign"), "Service.$File"))

    def test_grade_thresholds_are_distinct_from_pay_for_the_accepted_post(self):
        init = self.library("InitRecords")
        for key, expected in {
            "Rates": [120000, 180000, 270000, 400000, 600000, 850000, 1200000],
            "Reputations": [10, 10, 15, 20, 20, 25, 27],
            "Thresholds": [0, 6, 16, 30, 50, 75, 105],
        }.items():
            values = self.exact(init, f"Service.${key}")
            self.assertEqual([int(n) for n in re.findall(r"\d+", values)], expected)
        self.assertEqual(self.exact(self.library("Accrue"), "$Rate"), "Service.$Rates.{Service.$Post}")
        self.assertIsNone(self.library("Review").find(".//set_value[@name='Service.$Post']"))

    def test_participation_requires_manual_control_and_evidence(self):
        duty = self.library("Participation")
        valid = self.exact(duty, "$Valid")
        for guard in ("not @player.autopilottarget", "$Ship == player.ship",
                      "$Ship.speed gt 5m", "le 20km", "Service.$Cleared"):
            self.assertIn(guard, valid)
        auth = self.exact(self.library("FlightAccess"), "Service.$Cleared")
        for term in ("Service.$Personal", "$Ship != @Service.$Lease.$Hull", "$Ship.isnpcassignmentrestricted",
                     "Service.$Lease.$Contract == Service.$Contract", "player.occupiedship == $Ship"):
            self.assertIn(term, auth)
        self.assertIn("$Continuity", self.exact(duty, "$Moving"))
        self.assertIn("@Service.$Gunner == $Ship", self.exact(duty, "$Engaged"))
        objectives = [n.get("value") for n in duty.iter("do_if")
                      if n.find("run_actions[@ref='Conclude']") is not None]
        self.assertTrue(any("zone != Service.$FirstZone" in v and "5km" in v for v in objectives))
        self.assertTrue(any("$Here != Service.$OriginSector" in v for v in objectives))
        kill = self.md.find(".//cue[@name='CombatOutcome']//check_value").get("value")
        self.assertIn("event.param == $SeenTarget", kill)
        self.assertIn("$Useful", kill)

    def test_order_and_mission_guards(self):
        read = ET.tostring(self.library("ReadOrder"), encoding="unicode")
        for guard in ("$primarytarget", "$station", "lastattacker", "mayattack", "ishostileto", "isknown"):
            self.assertIn(guard, read)
        duty = self.library("ObserveDuty")
        recall = self.library("CheckRecall")
        self.assertEqual(set(self.md.iter("create_mission")),
                         {duty.find(".//create_mission"), recall.find(".//create_mission")})
        for owner, required, excluded in ((duty, "@Service.$DutyOpen", "Service.$Recall?"),
                                           (recall, "Service.$Recall?", "@Service.$DutyOpen")):
            guard = next(n for n in owner.iter() if n.find("create_mission") is not None)
            self.assertEqual(guard.find("create_mission").get("cue"), "Service")
            self.assertEqual(set(guard.get("value").split(" and ")),
                             {required, "not " + excluded, "not Service.hasmission"})
        self.assertIn("Service.$Ledger", self.exact(duty, "Service.$DutyOpen"))
        self.assertNotIn("player.age", self.exact(self.library("ReadOrder"), "$Key"))
        pause = duty.find("./do_if[@value='not $R.$Family']")
        self.assertIsNotNone(pause.find("./remove_value[@name='Service.$SampleShip']"))
        self.assertIsNone(pause.find("./run_actions"))

    def test_payment_intent_precedes_only_transfer_and_xp_is_limited(self):
        self.assertEqual(len(self.md.findall(".//reward_player")), 1)
        credit = self.library("Credit").find("do_if")
        self.assertIn("not Service.$Ledger.$Keys.indexof.{$Key}", credit.get("value"))
        nodes = list(credit)
        self.assertLess(nodes.index(credit.find("set_value[@exact=\"'pending'\"]")),
                        nodes.index(credit.find("do_if")))
        for lib, prefix in (("Settle", "salary:"), ("Conclude", "bonus:")):
            key = self.library(lib).find(".//run_actions[@ref='Credit']/param[@name='Key']")
            self.assertIn(prefix, key.get("value"))
        end = self.library("Conclude")
        self.assertIn("90min", end.find(".//do_while").get("value"))
        self.assertIsNotNone(end.find(".//do_if[@value='$Times.count lt 2']//set_value[@name='$F.$XP']"))
        self.assertIn("not $Refused", self.exact(end, "$Partial"))


    def test_native_unit_conversion_and_ledger_key_types(self):
        pay = self.library("Credit")
        pending = pay.find(".//set_value[@name='Service.$Ledger.$State.{$Slot}']")
        self.assertEqual(pending.get("exact"), "'pending'")
        guard = next(n for n in pay.iter("do_if") if n.find("reward_player") is not None)
        self.assertIn("$Slot gt 0", guard.get("value"))
        self.assertIn("== 'pending'", guard.get("value"))
        self.assertIsNotNone(pay.find(".//append_to_list[@name='Service.$Ledger.$Keys']"))
        self.assertNotIn("Service.$Ledger.{", ET.tostring(self.md.getroot(), encoding="unicode"))
        accrual = self.library("Accrue")
        self.assertEqual(self.exact(accrual, "Service.$EarnedUnits"), "($Rate)f * ($Span)f")
        self.assertEqual(self.exact(accrual, "Service.$Wages"), "(Service.$EarnedUnits / 3600)ct")
        self.assertIn("$T.sector.macro.id", self.exact(self.library("ReadOrder"), "$Key"))

    def test_war_attribution_requires_the_live_faction_goal_and_assigned_ship(self):
        front = self.library("Front")
        source = ET.tostring(front, encoding="unicode")
        for token in ("global.$FactionManagers.{Service.$Employer}.$Goals",
                      "FactionGoal_Invade_Space.Start", "FactionGoal_Hold_Space.Start",
                      "$G.$Target == $Target.sector", "$G.$CurrentPhaseSubGoals",
                      "$Unit.$OwnerGoal == $G", "$Unit.$Ships.indexof.{$Ship}",
                      "$G.$Phase == 'beachhead'", "$G.$Phase == 'retreat'"):
            self.assertIn(token, source)
        for action in self.md.iter("set_value"):
            self.assertFalse(action.get("name").startswith(("global.", "$G.", "$Unit.", "$Row.")))

    def test_temporary_personal_wing_has_a_revision_roster_and_revocation(self):
        wing = ET.tostring(self.library("Wing"), encoding="unicode")
        for token in ("assignment.interception", "assignment.defence", "$Ship.allsubordinates.count le 3",
                      "$Member.isclass.ship_s", "$Member.isplayerowned", "Service.$WingOffer == Service.$Revision"):
            self.assertIn(token, wing)
        validate = ET.tostring(self.library("ValidateWing"), encoding="unicode")
        self.assertIn("$M.{4} != Service.$Revision", validate)
        self.assertIn("Service.$Standing lt 15", validate)
        self.assertIsNotNone(self.library("Conclude").find(".//run_actions[@ref='EndWing']"))
        self.assertEqual(self.exact(self.library("EndWing"), "Service.$Post"), "2")

    def test_build_identity_and_no_free_supply(self):
        for action in ("create_ship", "add_ware", "set_object_hull", "destroy_object",
                       "transfer_money", "set_object_commander", "remove_object_commander"):
            self.assertIsNone(self.md.find(".//" + action))
        dispatch = self.library("Dispatch")
        self.assertIn("not $L.$Task?", dispatch.find("./do_if").get("value"))
        self.assertEqual(len(self.md.findall(".//add_build_to_construct_ship")), 1)
        task = dispatch.find(".//add_build_to_construct_ship")
        self.assertEqual(task.get("result"), "$L.$Task")
        self.assertEqual(task.get("faction"), "$L.$Employer")
        self.assertIsNone(task.find("override"))
        start = self.library("TrySlot")
        self.assertIn("not $Y.neededbuildresources.{$B}.count", start.find("./do_if").get("value"))
        self.assertEqual(start.find(".//process_build").get("build"), "$B")
        for cue, key in (("Completed", "event.param3"), ("Processing", "event.param3"), ("Withdrawn", "event.param")):
            cond = self.md.find(f".//cue[@name='{cue}']/conditions/check_value").get("value")
            self.assertIn(key + " == @$Lease.$Task", cond)
            self.assertIn("event.object == $Lease.$Yard", cond)
        receive = self.library("Receive")
        guard = receive.find("./do_if").get("value")
        for term in ("$Build == $L.$Task", "$Build.object == $L.$Yard", "$S.trueowner == $L.$Employer",
                     "not @$S.job", "$S.macro == $L.$Macro", "$L.$Processing", "$Build.transferredamount == 0Cr"):
            self.assertIn(term, guard)
        self.assertEqual(self.exact(receive, "$S"), "@$Build.buildobject")
        self.assertIn("$L.$Contract != Service.$Contract", receive.find("./do_if/do_if").get("value"))
        self.assertIsNone(receive.find(".//set_owner"))

    def test_withdrawal_retries_after_refusal_even_when_contract_has_ended(self):
        hangar = self.md.find(".//cue[@name='Hangar']")
        self.assertEqual(hangar.get("checkinterval"), "10s")
        self.assertEqual(hangar.find("conditions/check_value").get("value"), "$Lease?")
        self.assertEqual([r.get("ref") for r in hangar.iter("run_actions")], ["RecoverLease", "HangarTick"])
        self.assertIsNotNone(hangar.find("actions/do_if[@value='$Lease?']/run_actions[@ref='HangarTick']"))
        withdraw = self.library("Withdraw")
        self.assertEqual(self.exact(withdraw, "$L.$Withdrawn"), "true")
        for name in ("Withdraw", "HangarTick"):
            queue = next(n for n in self.library(name).findall("do_elseif")
                         if n.get("value") == "$L.$State == 'queued'")
            self.assertIsNotNone(queue.find(".//run_actions[@ref='RetryWithdrawal']"))
        self.assertEqual(queue.find("do_if").get("value"), "@$B.iscancelled")
        self.assertIsNotNone(queue.find("do_if/run_actions[@ref='CloseAsset']"))
        revoked = queue.find("do_elseif")
        self.assertEqual(revoked.get("value"), "@$L.$Withdrawn")
        self.assertIn("$B.isprocessing", revoked.find("do_if").get("value"))
        self.assertEqual(self.exact(revoked, "$L.$Processing"), "true")
        self.assertEqual([a.get("ref") for a in revoked.iter("run_actions")], ["RetryWithdrawal"])
        self.assertIsNone(revoked.find(".//remove_value"))
        for cue in ("Restore", "Release"):
            actions = self.library(cue) if cue == "Release" else self.md.find(".//cue[@name='Restore']")
            for node in actions:
                self.assertNotIn("$Lease", node.get("name", ""))
        self.assertIsNotNone(self.md.find(".//cue[@name='Toggle']/actions/do_if"))
        self.assertIn("not $Lease?", self.md.find(".//cue[@name='Toggle']/actions/do_if").get("value"))

    def test_only_the_original_unstarted_task_can_be_aborted(self):
        retry = self.library("RetryWithdrawal")
        self.assertEqual(self.exact(retry, "$L"), "Service.$Lease")
        self.assertEqual(self.exact(retry, "$Y"), "@$L.$Yard")
        self.assertEqual(self.exact(retry, "$B"), "@$L.$Task")
        gate = retry.find("do_if")
        abort = gate.find("abort_build")
        self.assertEqual(self.md.findall(".//abort_build"), [abort])
        self.assertEqual(abort.attrib, {"container": "$Y", "build": "$B"})
        self.assertCountEqual(" ".join(gate.get("value").split()).split(" and "), (
            "@$L.$Withdrawn and $L.$State == 'queued' and @$B.exists and $B.isshipbuild "
            "and @$Y.isoperational and $Y.trueowner == $L.$Employer and $B.object == $Y "
            "and $B.faction == $L.$Employer and $B.macro == $L.$Macro and $Y.builds.queued.indexof.{$B} gt 0 "
            "and $B.price == 0Cr and $B.transferredamount == 0Cr and not $B.iscancelled "
            "and not @$L.$Processing and not $B.isprocessing and $Y.canabortbuild.{$B}").split(" and "))
        for action in ("reward_player", "transfer_money", "set_owner", "remove_value",
                       "add_build_to_construct_ship", "run_actions", "process_build"):
            self.assertIsNone(retry.find(".//" + action))

    def test_late_completion_closes_without_issue_or_refund(self):
        completed = self.md.find(".//cue[@name='Completed']")
        self.assertIsNotNone(completed.find("actions/run_actions[@ref='Receive']"))
        self.assertNotIn("$Active", completed.find("conditions/check_value").get("value"))
        receipt = self.library("Receive").find("do_if")
        self.assertIn("(@$L.$Processing or @$L.$Withdrawn)", receipt.get("value"))
        retired = receipt.find("do_if")
        for token in ("not Service.$Active", "@$L.$Withdrawn", "$L.$Contract != Service.$Contract"):
            self.assertIn(token, retired.get("value"))
        self.assertEqual([a.get("ref") for a in retired], ["CloseAsset"])
        self.assertEqual(self.exact(receipt.find("do_else"), "$L.$State"), "'delivery'")
        close = self.library("CloseAsset")
        self.assertEqual(self.md.findall(".//remove_value[@name='Service.$Lease']"),
                         [close.find("remove_value[@name='Service.$Lease']")])
        for node in (retired, close, self.md.find(".//cue[@name='Withdrawn']")):
            for tag in ("reward_player", "set_owner", "transfer_money", "add_build_to_construct_ship"):
                self.assertIsNone(node.find(".//" + tag))

    def test_loan_is_scoped_to_the_sortie(self):
        launch = self.library("Launch")
        land = self.library("Land")
        self.assertEqual(len(self.md.findall(".//set_owner")), 2)
        for lib, owner in ((launch, "faction.player"), (land, "$L.$Employer")):
            self.assertEqual(self.exact(lib, "$S"), "$L.$Hull" if lib == launch else "@$L.$Hull")
            self.assertEqual(lib.find(".//set_owner").get("object"), "$S")
            self.assertEqual(lib.find(".//set_owner").get("faction"), owner)
            self.assertIn("not @$S.job", lib.find("./do_if").get("value"))
            self.assertIn("$S.idcode == $L.$Code", lib.find("./do_if").get("value"))
        self.assertIn("not $S.dock", launch.find("./do_if").get("value"))
        self.assertEqual(launch.find(".//set_object_sellable").get("sellable"), "false")
        self.assertEqual(launch.find(".//set_object_npc_assignment_restricted").get("restricted"), "true")
        park = self.md.find(".//cue[@name='Park']")
        for signal in ("event_object_docked", "event_player_stopped_control"):
            self.assertIsNotNone(park.find(".//" + signal))
        self.assertIsNotNone(park.find(".//run_actions[@ref='Land']"))
        self.assertIsNotNone(self.library("Release").find(".//run_actions[@ref='Withdraw']"))
        command = set(self.library("IssuePlan").iter("create_order"))
        self.assertEqual(len(command), 4)
        self.assertEqual({order.get("id") for order in command},
                         {"'Attack'", "'ProtectShip'", "'ProtectPosition'", "'Recon'"})
        for order in self.md.iter("create_order"):
            if order in command:
                self.assertEqual((order.get("object"), order.get("name")), ("$U", "$E.$Order"))
                continue
            self.assertIn(order.get("object"), ("$S", "$L.$Hull"))
            self.assertIn(order.get("id"), ("'Wait'", "'DockAndWait'", "'Repair'"))

    def test_seat_handoff_waits_for_the_ferry_pilot_and_rechecks_location(self):
        launch = self.library("Launch")
        self.assertIsNone(launch.find(".//teleport_player"))
        self.assertEqual(self.exact(launch, "$L.$SeatAfter"), "player.age + 15s")
        tick = self.library("HangarTick")
        # In X4 9.00 a seated player is also reported as the assigned pilot.
        check = next(n for n in tick.iter("do_elseif") if n.get("value").startswith("$L.$State == 'handoff' or"))
        self.assertIn("($S.assignedpilot and player.controlled != $S)", check.find("do_if").get("value"))
        handoff = next(n for n in tick.iter("do_elseif") if "and $L.$SeatAfter?" in n.get("value"))
        guard = handoff.find("do_if")
        for check in ("player.container != $L.$BoardRequest", "player.sector != $S.sector",
                      "$S.distanceto.{player.container} gt 15km", "player.age ge $L.$Until"):
            self.assertIn(check, guard.get("value"))
        self.assertIsNotNone(guard.find("run_actions[@ref='Land']"))
        ready = handoff.find("do_elseif")
        self.assertEqual(ready.get("value"), "player.age ge $L.$SeatAfter")
        self.assertIsNotNone(ready.find("remove_value[@name='$L.$SeatAfter']"))
        self.assertEqual(ready.find("teleport_player").get("object"), "$S")
        self.assertEqual(ready.find("teleport_player").get("control"), "true")

    def test_custody_is_retained_until_safe_exit(self):
        land = self.library("Land").find("do_if")
        guard = land.find("do_if")
        for term in ("player.controlled == $S", "player.ship == $S", "player.occupiedship == $S",
                     "$S.cargo.count", "$S.people.count", "$S.allsubordinates.count", "$S.commander", "$S.assignedpilot"):
            self.assertIn(term, guard.get("value"))
        self.assertEqual(self.exact(guard, "$L.$State"), "'disembark'")
        self.assertIsNone(guard.find(".//set_owner"))
        self.assertIsNotNone(land.find("do_else//set_owner"))
        check = next(node for node in self.library("HangarTick").iter("do_elseif")
                     if node.get("value") == "$L.$State == 'disembark'")
        self.assertIn("not @$L.$Withdrawn", check.find("do_if").get("value"))
        self.assertIn("not $S.dock", check.find("do_if").get("value"))
        self.assertIsNotNone(check.find("do_else/run_actions[@ref='Land']"))

    def test_renewal_cannot_bypass_airframe_cooldown(self):
        request = self.library("RequestFighter").find("do_if")
        self.assertIn("$NextIssue", request.find("do_if").get("value"))
        retry = request.find("do_elseif").get("value")
        self.assertIn("$Grade le (if Service.$File.$LastGrade? then Service.$File.$LastGrade else Service.$File.$LastPost)", retry)
        self.assertIn("Service.$File.$LastDelivery + 120min", retry)
        self.assertIsNotNone(request.find("do_else/run_actions[@ref='Dispatch']"))
        receipt = self.library("Receive").find("do_if")
        self.assertEqual(self.exact(receipt, "$L.$File.$LastDelivery"), "player.age")
        self.assertEqual(self.exact(receipt, "$L.$File.$LastPost"), "$L.$Post")
        for name in ("Release", "Sign"):
            self.assertNotIn("$LastDelivery", ET.tostring(self.library(name), encoding="unicode"))

    def test_loss_and_repair_never_mint_a_ship_or_cash(self):
        loss = self.md.find(".//cue[@name='Loss']")
        self.assertIn("event.object == @$Lease.$Hull", loss.find(".//check_value").get("value"))
        self.assertIn("120min", self.exact(loss, "$Lease.$File.$NextIssue"))
        self.assertIn("Service.$File.$NextIssue", self.library("RequestFighter").find("./do_if/do_if").get("value"))
        for node in (loss, self.library("ServiceHull"), self.library("Reconcile")):
            self.assertIsNone(node.find(".//reward_player"))
            self.assertIsNone(node.find(".//add_build_to_construct_ship"))
        self.assertEqual(self.library("ServiceHull").find(".//create_order").get("id"), "'Repair'")

    def test_live_intercept_and_assist_need_personal_fire(self):
        source = ET.tostring(self.library("ReadOrder"), encoding="unicode")
        for term in ("Service.$Post ge 2", "lastattacker", "$Threat.sector == $Protect.sector",
                     "$Ship.mayattack.{$Threat}", "90s", "'Intercept'"):
            self.assertIn(term, source)
        hit = self.md.find(".//cue[@name='Hit']")
        self.assertIsNotNone(hit.find(".//event_player_attacked_object"))
        self.assertIsNotNone(hit.find(".//run_actions[@ref='ReadOrder']"))
        self.assertIn("event.param == $SeenTarget", hit.find(".//check_value").get("value"))
        kill = self.md.find(".//cue[@name='CombatOutcome']//check_value").get("value")
        for term in ("event.object == $SeenTarget", "@event.param.trueowner == $Employer", "$Gunner == player.controlled"):
            self.assertIn(term, kill)

    def test_no_ship_start_and_senior_airframe_limits(self):
        dispatch = self.library("Dispatch").find("./do_if").get("value")
        for token in ("Service.$Active", "$L.$Contract == Service.$Contract", "$L.$Employer == Service.$Employer",
                      "not $L.$Task?", "uivalue ge 10"):
            self.assertIn(token, dispatch)
        for token in ("$Commander", "player.ship", "player.controlled"):
            self.assertNotIn(token, dispatch)
        request = self.library("RequestFighter").find("do_if")
        self.assertIn("Service.$Post le 2", request.get("value"))
        self.assertEqual(self.exact(self.library("RequestFighter"), "$Grade"),
                         "if $Tier then $Tier else (if $Light then 1 else Service.$Post)")
        self.assertIn("$Grade le", request.find("do_elseif").get("value"))
        self.assertIn("$Post=$Minimum, $Grade=$Grade, $Size=$Sizes.{$Grade}", self.exact(request, "Service.$Lease"))
        self.assertIsNone(self.library("Dispatch").find(".//set_owner"))

    def test_posting_uses_live_orders_and_keeps_old_billet_on_refusal(self):
        personnel = self.md.find(".//cue[@name='Personnel']/actions")
        change = next(n for n in personnel if n.find("run_actions[@ref='ChoosePosting']") is not None)
        for term in ("$Post ge 2", "@event.param.{4} == $Revision", "not $Recall?", "not $Mandate?",
                     "not @$Milestone", "not @$Useful", "not $Gunner?"):
            self.assertIn(term, change.get("value"))
        for preference in ("near", "front", "route", "recon", "hq"):
            self.assertIn(f"@event.param.{{5}} == '{preference}'", change.get("value"))
        decision = self.library("ChoosePosting")
        self.assertIn("@$Old == @Service.$Commander", decision.find("do_if").get("value"))
        self.assertIsNone(decision.find("do_if//run_actions[@ref='Conclude']"))
        self.assertIsNotNone(decision.find("do_else/run_actions[@ref='Conclude']"))
        assign = self.library("Assign")
        fleet = assign.find("do_else/find_ship_by_true_owner")
        self.assertEqual(fleet.get("faction"), "Service.$Employer")
        self.assertEqual(fleet.get("jobtags"), "tag.military")
        self.assertIn("$Hops lt 0", self.exact(assign, "$Score"))
        self.assertIsNone(assign.find(".//remove_value[@name='Service.$Commander']"))
        self.assertIsNone(assign.find(".//create_order"))

    def test_route_changes_and_dock_need_recent_manual_evidence(self):
        duty = self.library("ObserveDuty")
        self.assertLess(list(duty).index(next(n for n in duty if n.find("run_actions[@ref='CheckArrival']") is not None)),
                        list(duty).index(duty.find("run_actions[@ref='ReadOrder']")))
        change = next(n for n in duty.findall("./do_elseif") if "20s" in n.get("value"))
        self.assertIn("$R.$Family le 2", change.get("value"))
        self.assertIsNone(change.find(".//run_actions"))
        self.assertIsNotNone(change.find("remove_value[@name='Service.$SampleShip']"))
        proof = self.library("Participation")
        self.assertEqual(self.exact(proof, "Service.$Destination"), "$T.assigneddock.container")
        self.assertIn("$Ship == @Service.$Actor", self.exact(proof, "$Valid"))
        arrival = self.library("CheckArrival").find("do_if")
        for token in ("@$Convoy.dock.container == Service.$Destination", "Service.$Useful", "Service.$Milestone",
                      "@Service.$SampleShip == player.controlled", "not @player.autopilottarget",
                      "Service.$OriginSector == player.sector", "90s", "not Service.$PendingChange?",
                      "not Service.$MissingSince?", "le 20km"):
            self.assertIn(token, arrival.get("value"))
        self.assertIsNotNone(arrival.find("./do_if[@value='Service.$Cleared']/run_actions[@ref='Conclude']"))
        for key in ("Destination", "PendingChange", "Actor"):
            self.assertIsNotNone(self.library("Conclude").find(f".//remove_value[@name='Service.${key}']"))

    def test_recon_is_a_real_senior_route_and_stations_need_an_attack(self):
        reader = self.library("ReadOrder")
        recon = next(n for n in reader if n.find("set_value[@exact='@$O.$targetspace']") is not None)
        self.assertIn("$Kind == 'Recon' and Service.$Post ge 2", recon.get("value"))
        self.assertIn("$T.isknown", recon.find("do_if").get("value"))
        self.assertEqual(self.exact(recon, "$Family"), "1")
        self.assertIn("recon:%1:%2", self.exact(reader, "$Key"))
        self.assertIn("$Kind == 'Attack' and @$T.isclass.station", ET.tostring(reader, encoding="unicode"))
        self.assertIn("player.zone == $T", self.exact(self.library("Participation"), "$Valid"))
        hit = self.md.find(".//cue[@name='Hit']//check_value").get("value")
        for test in ("@event.param.container == $SeenTarget", "@event.param.trueowner == $Opponent"):
            self.assertIn(test, hit)

    def test_recall_is_exclusive_has_no_bonus_and_cannot_pay_for_backtracking(self):
        start = self.library("RecallPilot").find("do_if")
        self.assertIn("$Base.trueowner == Service.$Employer", start.get("value"))
        self.assertIn("$Craft.gatedistance.{$Base} ge 0", start.get("value"))
        self.assertLess(list(start).index(start.find("run_actions[@ref='Conclude']")),
                        list(start).index(start.find("set_value[@name='Service.$Recall']")))
        recall = self.library("CheckRecall")
        self.assertIn("$Back.$Contract != Service.$Contract", recall.find("do_if").get("value"))
        evidence = next(n for n in recall.iter("do_if") if n.find("run_actions[@ref='CountInterval']") is not None)
        for token in ("$Gates lt $Back.$BestGates", "$Range + 100m lt $Back.$BestRange", "le 11s"):
            self.assertIn(token, evidence.get("value"))
        guard = next(n for n in recall.iter("do_if") if evidence in list(n))
        for token in ("Service.$Cleared", "player.controlled == $Returning", "not @player.autopilottarget"):
            self.assertIn(token, guard.get("value"))
        self.assertIsNotNone(self.md.find(".//cue[@name='Restore']//remove_value[@name='$Recall.$Sample']"))
        self.assertIsNotNone(self.library("Release").find(".//run_actions[@ref='EndRecall']"))
        self.assertIsNotNone(self.md.find(".//cue[@name='Loss']//run_actions[@ref='EndRecall']"))
        for node in (recall, self.library("EndRecall")):
            for ref in ("Credit", "Review", "Conclude"):
                self.assertIsNone(node.find(f".//run_actions[@ref='{ref}']"))
            self.assertIsNone(node.find(".//reward_player"))

    def test_interval_cannot_cross_pay_window_twice(self):
        step = self.library("CountInterval").find("do_if")
        self.assertIn("Service.$Active", step.get("value"))
        self.assertIn("player.age - $Since le 11s", step.get("value"))
        self.assertIn("10s", self.exact(step, "$Span"))
        self.assertIn("Service.$PayDue", self.exact(step, "$End"))
        self.assertEqual([n.get("ref") for n in step.iter("run_actions")], ["Accrue", "Settle", "Accrue"])
        self.assertEqual([n.get("value") for n in step.iter("param")], ["$First", "$Span - $First"])

    def test_ambiguous_identity_never_authorises_fire_or_the_handoff(self):
        reader = ET.tostring(self.library("ReadOrder"), encoding="unicode")
        for guard in ("@$T.owner != @$T.trueowner", "$Threat.owner == $Threat.trueowner",
                      "@$Ship.owner != Service.$Employer"):
            self.assertIn(guard, reader)
        hit = self.md.find(".//cue[@name='Hit']//check_value").get("value")
        self.assertIn("$SeenTarget.owner == $Opponent and $SeenTarget.trueowner == $Opponent", hit)
        for guard in (self.exact(self.library("FlightAccess"), "Service.$Cleared"),
                      self.library("Launch").find("do_if").get("value"),
                      self.library("Dispatch").find("do_if").get("value")):
            self.assertIn("ishostileto.{faction.player}", guard)
            self.assertIn("uivalue ge 10", guard)
        change = next(n for n in self.library("ObserveDuty").findall("do_elseif") if "20s" in n.get("value"))
        self.assertIn("not @$R.$Front and $R.$Type != 'Intercept'", change.get("value"))

    def test_no_discipline_without_repeated_attributed_fire_after_warning(self):
        fire = self.md.find(".//cue[@name='FriendlyFire']")
        for token in ("@$DutyOpen", "event.param == @$Commander", "$Commander.trueowner == $Employer",
                      "@player.target == $Commander", "$Commander.lastattacker == player.controlled",
                      "not $Commander.mayattack.{player.ship}", "not $MissingSince?", "not $PendingChange?"):
            self.assertIn(token, fire.find("conditions/check_value").get("value"))
        paths = list(fire.iter("run_actions"))
        self.assertEqual([n.get("ref") for n in paths], ["FlightAccess", "ReadOrder", "Sanction"])
        self.assertEqual(self.md.findall(".//run_actions[@ref='Sanction']"), [paths[-1]])
        warning = next(n for n in fire.iter("do_if") if n.find("show_help") is not None)
        self.assertIn("$FireWarning.$Revision != $Revision", warning.get("value"))
        self.assertIsNone(warning.find(".//run_actions"))
        repeat = fire.find(".//do_elseif")
        self.assertIn("$FireWarning.$Last + 2s", repeat.get("value"))
        self.assertIn("$FireWarning.$Hits ge 3", repeat.find("do_if").get("value"))
        self.assertIn("$FireWarning.$Start + 10s", repeat.find("do_if").get("value"))
        self.assertIsNotNone(self.md.find(".//cue[@name='Restore']//remove_value[@name='$FireWarning']"))
        self.assertIsNotNone(self.library("Conclude").find(".//remove_value[@name='Service.$FireWarning']"))

    def test_review_uses_distinct_episodes_and_earned_flight_time(self):
        decision = self.library("Sanction").find("do_if")
        self.assertIn("not Service.$Ledger.$Keys.indexof.{Service.$Episode}", decision.get("value"))
        self.assertIn("$D.$Success + (if $D.$Sanction == 1 then 1 else 2)", self.exact(decision, "$D.$ReviewWins"))
        self.assertIn("$D.$Hours + (if $D.$Sanction == 1 then 30min else 60min)", self.exact(decision, "$D.$ReviewHours"))
        self.assertEqual(self.exact(decision, "$D.$BarredUntil"), "player.age + 120min")
        self.assertEqual(self.exact(decision, "$D.$Rank"), "[1, $D.$Rank - 1].max")
        self.assertIsNone(decision.find(".//set_value[@name='$D.$Highest']"))
        self.assertIsNone(decision.find(".//set_value[@name='$D.$XP']"))
        review = self.md.find(".//cue[@name='Personnel']/actions/do_if").get("value")
        for token in ("@event.param.{4} == $File.$Incident", "$File.$Success ge $File.$ReviewWins",
                      "$File.$Hours ge $File.$ReviewHours", "$File.$Sanction ge 2"):
            self.assertIn(token, review)
        for name in ("Review", "RequestFighter"):
            self.assertIn("$Sanction lt 2", self.library(name).find("do_if").get("value"))
        hire = self.md.find(".//cue[@name='Toggle']/actions/do_if").get("value")
        self.assertIn("player.age ge $Files.{event.param.owner}.$BarredUntil", hire)
        self.assertIn("not $Lease?", hire)

    def test_awards_are_once_per_employer_and_never_grant_money_or_grade(self):
        titles = self.library("Distinction")
        guard = titles.findall("do_if")[1]
        self.assertEqual(guard.get("value"), "not Service.$File.$Awards.{$Award}?")
        self.assertEqual(self.exact(guard, "Service.$File.$Awards.{$Award}"),
                         "[player.age,Service.$Contract,Service.$Revision]")
        self.assertEqual([n.get("ref") for n in titles.iter("run_actions")], ["Record"])
        awards = self.md.findall(".//run_actions[@ref='Distinction']/param")
        self.assertEqual(sorted(n.get("value") for n in awards), ["1", "2", "3", "4"])
        returned = next(n for n in self.library("EndRecall").iter("do_if")
                        if n.find("run_actions[@ref='Distinction']") is not None)
        self.assertIn("not @player.autopilottarget", returned.get("value"))
        self.assertIn("$Approach le 90s", returned.get("value"))
        self.assertIn("@Service.$ThreatenedConvoy == Service.$Revision",
                      ET.tostring(self.library("Conclude"), encoding="unicode"))

    def test_wharf_outage_before_revocation_keeps_receipt_paths_live(self):
        tick = self.library("HangarTick")
        queued = tick.find("""do_elseif[@value="$L.$State == 'queued'"]""")
        lost = next(n for n in queued.findall("do_elseif") if "not @$B.exists" in n.get("value"))
        self.assertEqual([(n.tag, n.get("name")) for n in lost], [("set_value", "$L.$Status")])
        older = next(n for n in tick if "$L.$Bill?" in n.get("value", ""))
        self.assertIn("not $L.$Hull?", older.get("value"))
        self.assertEqual(older.find("do_if").get("value"), "@$B.iscancelled")
        verified = older.find("do_elseif")
        for token in ("$B.object == $Y", "$Y.trueowner == $L.$Employer", "$B.faction == $L.$Employer",
                      "$B.macro == $L.$Macro", "$B.price == 0Cr", "$B.transferredamount == 0Cr",
                      "$B.isprocessing or $Y.builds.queued.indexof.{$B} gt 0"):
            self.assertIn(token, verified.get("value"))
        self.assertEqual(self.exact(verified, "$L.$State"), "'queued'")
        self.assertIsNotNone(verified.find(".//run_actions[@ref='RetryWithdrawal']"))
        self.assertIsNone(verified.find(".//run_actions[@ref='CloseAsset']"))
        for cue, key in (("Completed", "event.param3"), ("Processing", "event.param3"), ("Withdrawn", "event.param")):
            cond = self.md.find(f".//cue[@name='{cue}']/conditions/check_value").get("value")
            self.assertIn("$Lease.$State == 'review' and $Lease.$Bill? and not $Lease.$Hull?", cond)
            self.assertIn(f"{key} != null and {key} == @$Lease.$Task", cond)

    def test_rebase_preserves_receipt_and_requires_an_empty_verified_ship(self):
        personnel = self.md.find(".//cue[@name='Personnel']/actions")
        change = next(n for n in personnel.iter("do_elseif") if n.find("run_actions[@ref='Rebase']") is not None)
        self.assertIn("@$Lease.$Hull.dock.container == event.param.{5}", change.get("value"))
        guard = self.library("Rebase").find("do_if")
        for term in ("$L.$Contract == Service.$Contract", "$L.$State == 'ready'", "not @$L.$Withdrawn",
                     "$S.trueowner == $L.$Employer", "$S.idcode == $L.$Code", "$S.macro == $L.$Macro",
                     "not @$S.job", "player.ship != $S", "not $S.people.count", "not $S.cargo.count",
                     "not $S.allsubordinates.count", "$S.gatedistance.{$Base} ge 0", "$Base.trueowner == $L.$Employer",
                     "$L.$Travel.object == $S", "$L.$Travel.id == 'DockAndWait'"):
            self.assertIn(term, guard.get("value"))
        self.assertIsNotNone(guard.find("do_if[@value='not @$L.$Travel.exists']/run_actions[@ref='Homebound']"))
        for name in ("Rebase", "LocateWharf", "Homebound", "ServiceHull"):
            actions = self.library(name)
            for verb in ("add_build_to_construct_ship", "teleport_player", "set_owner"):
                self.assertIsNone(actions.find(".//" + verb))
            for field in ("Yard", "Task", "Macro", "Hull", "Bill"):
                self.assertIsNone(actions.find(f".//set_value[@name='$L.${field}']"))

    def test_repair_and_return_can_find_a_surviving_employer_wharf(self):
        depots = ET.tostring(self.library("LocateWharf"), encoding="unicode")
        for term in ("$Site.trueowner == $L.$Employer", "$Site.isoperational", "$Site.canequipclass.{$S.class}", "$Site.dock.{$S.docksize}",
                     "$Site.lastattacktime", "$S.gatedistance.{$Site}", "$Distance ge 0"):
            self.assertIn(term, depots)
        self.assertEqual(self.exact(self.library("ServiceHull"), "$Y"), "@$L.$Depot")
        home = self.library("Homebound")
        self.assertEqual(self.exact(home, "$L.$DepotCheck"), "player.age + 2min")
        self.assertIsNone(home.find(".//run_actions[@ref='CloseAsset']"))
        returned = next(n for n in self.library("Ferry").iter("do_if")
                        if n.find("run_actions[@ref='CloseAsset']") is not None)
        self.assertIn("$Dock.trueowner == $L.$Employer", returned.get("value"))
        self.assertIn("$Dock.isoperational", returned.get("value"))

    def test_research_probe_operates_only_on_a_new_hull(self):
        game = ET.parse(CAREERS / "LivingCareers.xml")
        probe = ET.parse(MODS / "x4_living_careers_probe" / "md" / "LivingCareersProbe.xml")
        for action in ("create_ship", "set_object_commander", "remove_object_commander", "destroy_object"):
            self.assertIsNone(game.find(f".//{action}"))
        self.assertEqual([ship.get("name") for ship in probe.iter("create_ship")], ["$Loan"])
        self.assertIsNone(probe.find(".//destroy_object"))
        self.assertIsNone(probe.find(".//create_order"))
        for action in ("set_owner", "set_object_commander", "remove_object_commander", "set_object_sellable"):
            self.assertEqual({n.get("object") for n in probe.iter(action)}, {"$Loan"})
        self.assertEqual([n.get("faction") for n in probe.iter("set_owner")],
                         ["faction.player", "faction.argon"])
        self.assertEqual([n.get("sellable") for n in probe.iter("set_object_sellable")],
                         ["false", "true"])

    def test_command_is_a_bounded_reservation_not_an_ownership_transfer(self):
        draft = self.library("DraftDetail")
        limits = ast.literal_eval(self.exact(draft, "$Limits"))
        self.assertEqual(limits, [[1, 0, 0, 0], [2, 0, 0, 0], [3, 0, 0, 0], [8, 2, 0, 0],
                                  [12, 4, 2, 0], [18, 6, 4, 1], [24, 8, 6, 2]])
        self.assertEqual(self.exact(draft, "$Limit"), "if $Trial then $Limits.{1} else $Limits.{$Grade}")
        free = draft.find(".//find_ship_by_true_owner")
        self.assertEqual([free.get(k) for k in ("faction", "space", "jobtags", "commandeerable")],
                         ["$D.$Employer", "$D.$Sector", "tag.military", "true"])
        for term in ("$Hull.allsubordinates", "$Hull != $Lead", "$Hull != $D.$Target", "not $Hull.commander",
                     "$Hull.order == $Hull.defaultorder", "$Member.isplayerowned", "$Member == @Service.$Lease.$Hull",
                     "$Delta.{$Index} + $D.$Size.{$Index} gt $Limit.{$Index}", "$D.$Groups == 3"):
            self.assertIn(term, ET.tostring(draft, encoding="unicode"))
        self.assertIsNone(draft.find(".//commandeer_object"))
        self.assertIsNone(draft.find(".//create_order"))
        for verb in ("set_object_commander", "remove_object_commander", "remove_all_orders", "set_default_order",
                     "set_job", "remove_job", "create_ship"):
            self.assertIsNone(self.md.find(f".//{verb}"))

    def test_deploy_revalidates_commission_mission_and_role_before_writing(self):
        source = ET.tostring(self.library("CommandSource"), encoding="unicode")
        for term in ("$Ticket.$Contract == Service.$Contract", "$Ticket.$Revision == Service.$Revision",
                     "$Ticket.$Episode == Service.$Episode", "$Ticket.$Employer == Service.$Employer",
                     "$Lead.order == $Ticket.$Source", "$Lead.assignedpilot == $Ticket.$Pilot",
                     "$Now.$Front == $Ticket.$Front", "$Now.$Target == $Ticket.$Target",
                     "$Grade lt 6 or @$Ticket.$Front.exists", "$Ticket.$Front.$Phase == @$Ticket.$Phase",
                     "$Actor == $Ticket.$Actor", "not @player.autopilottarget", "not Service.$Mandate?",
                     "$Ticket.$Trial or @Service.$File.$ReleasedTrial"):
            self.assertIn(term, source)
        deploy = self.library("Deploy")
        gate = deploy.find("do_if")
        for term in ("Service.$Authority", "$D.$Until ge player.age", "not Service.$Releasing?", "Service.$Permitted"):
            self.assertIn(term, gate.get("value"))
        access = self.exact(self.library("PlanAccess"), "Service.$Permitted")
        self.assertIsNotNone(deploy.find("run_actions[@ref='PlanAccess']"))
        for term in ("not $D.$Trial",
                     "$Plan == 3 and $D.$Grade ge 3 and Service.$Family ge 3", "$Plan == 4 and $D.$Grade ge 4",
                     "$Plan == 5 and $D.$Grade ge 5"):
            self.assertIn(term, access)
        transaction = gate.find("do_for_each")
        steps = [e.tag if e.tag != "run_actions" else e.get("ref") for e in transaction.iter()]
        self.assertLess(steps.index("CheckDetail"), steps.index("commandeer_object"))
        dispatch = gate.find("do_if[@value='not @$D.$Failed']")
        self.assertLess(list(gate).index(transaction), list(gate).index(dispatch))
        self.assertIsNotNone(dispatch.find("run_actions[@ref='IssuePlan']"))
        self.assertEqual(self.md.findall(".//commandeer_object"), transaction.findall("commandeer_object"))
        self.assertIsNotNone(gate.find("do_if[@value='@$D.$Failed']/run_actions[@ref='StandDown']"))
        strike = next(e for e in self.library("IssuePlan").iter("do_if") if e.find("create_order") is not None)
        for term in ("$D.$Target.trueowner == Service.$Opponent", "$U.mayattack.{$D.$Target}", "ishostileto"):
            self.assertIn(term, strike.get("value"))
        self.assertEqual(strike.find("create_order/param").get("value"), "$D.$Target")

    def test_command_receipt_survives_reload_and_critical_orders(self):
        restore = self.md.find(".//cue[@name='Restore']")
        self.assertIsNone(restore.find(".//create_order"))
        self.assertEqual(self.exact(restore, "$Command.$Confirmed"), "false")
        for var in ("$Releasing", "$Command", "$Lease", "$Commission"):
            self.assertIsNone(restore.find(f".//remove_value[@name='{var}']"))
        monitor = self.md.find(".//cue[@name='Operations']")
        self.assertEqual(monitor.find("conditions/check_value").get("value"), "$Command? or $Releasing?")
        self.assertIsNotNone(self.library("Conclude").find(".//run_actions[@ref='StandDown']"))
        self.assertIn("not $Releasing?", self.md.find(".//cue[@name='Toggle']/actions/do_if").get("value"))
        release = self.library("ReturnDetail")
        for term in ("$U.idcode == $E.$Code", "$U.job == $E.$Job", "$U.trueowner == $D.$Employer",
                     "not @$E.$Detached and $U.iscommandeered", "$E.$Order.object == $U", "$E.$Order.id == $E.$Kind",
                     "$E.$Order.state != orderstate.critical", "$E.$CancelAt", "not $Wait",
                     "$U.order == $E.$Base", "$E.$Base.isrunning", "$D.$Trial and @$D.$Confirmed and $Back == $Total"):
            self.assertIn(term, ET.tostring(release, encoding="unicode"))
        self.assertEqual([e.get("order") for e in release.iter("cancel_order")], ["$E.$Order"])
        self.assertEqual([e.get("object") for e in release.iter("release_commandeered_object")], ["$U"])
        self.assertIsNotNone(release.find(".//do_if[@value='@$E.$Order.exists']/set_value[@name='$Wait']"))
        self.assertIsNotNone(release.find(".//do_elseif[@value='not @$E.$Detached and $U.iscommandeered']/do_if/release_commandeered_object"))
        self.assertIsNotNone(release.find(".//do_if[@value='$E.$Reserved and not @$E.$Order.exists and (@$E.$Detached or not $U.iscommandeered)']/set_value[@name='$E.$Released']"))
        self.assertIsNotNone(release.find(".//do_if[@value='$U.iscommandeered']/set_value[@name='$Wait']"))
        self.assertIsNone(release.find(".//set_owner"))

    def test_no_command_credit_for_an_offer_or_a_stationary_group(self):
        observe = self.library("ObserveCommand")
        for term in ("$U.order == $O and $O.isrunning", "$P.distanceto.{$E.$Origin} gt 100m",
                     "$P.distanceto.{$E.$Sample} gt 50m", "$Proof.keys.count == $D.$Groups", "$D.$LastProof + 9s"):
            self.assertIn(term, ET.tostring(observe, encoding="unicode"))
        for lib in ("DraftDetail", "Deploy", "ObserveCommand", "ReturnDetail", "CommandMerit"):
            for action in ("reward_player", "run_actions[@ref='Accrue']", "run_actions[@ref='Credit']",
                           "set_value[@name='$F.$XP']"):
                self.assertIsNone(self.library(lib).find(".//" + action))
        outcome = self.md.find(".//cue[@name='CombatOutcome']//check_value").get("value")
        for term in ("$Command.$Strikers.indexof.{event.param}", "$Command.$Target == $SeenTarget",
                     "$Command.$Lead == $Commander", "$Commander.order == $Command.$Source"):
            self.assertIn(term, outcome)
        merit = self.library("CommandMerit")
        for field in ("WingOps", "Regrouped", "SquadronOps", "Relieved", "TaskFamilies", "FormationOps", "FleetOps"):
            self.assertIsNotNone(self.library("FileCommand").find(f".//set_value[@name='$F.${field}']"))
            self.assertIsNone(merit.find(f".//set_value[@name='$F.${field}']"))
        self.assertEqual(self.exact(merit, "$D.$Completed"), "$Full")
        receipt = self.library("ReturnDetail").find(".//do_elseif[@value='@$D.$Completed']")
        self.assertIsNotNone(receipt.find("do_if[@value='$Back == $Total and $D.$Family?']/run_actions[@ref='FileCommand']"))
        self.assertIn("$E.$Ship == $Old.$Ship", ET.tostring(merit, encoding="unicode"))
        self.assertIn("$E.$Kind != $Old.$Kind", ET.tostring(merit, encoding="unicode"))
        self.assertEqual(len(self.md.findall(".//run_actions[@ref='CommandMerit']")), 1)
        close = self.library("Conclude")
        ledger = close.find(".//do_if[@value='not Service.$Ledger.$Keys.indexof.{Service.$Episode}']")
        self.assertIsNotNone(ledger.find(".//run_actions[@ref='CommandMerit']"))
        self.assertEqual(len(list(self.md.iter("reward_player"))), 1)

    def test_capital_hulls_use_the_original_yard_pipeline_and_empty_hangars(self):
        req = self.library("RequestFighter")
        self.assertEqual(self.exact(req, "$Sizes"),
                         "[class.ship_s,class.ship_s,class.ship_m,class.ship_l,class.ship_xl]")
        self.assertEqual(self.exact(req, "$Minimum"), "if $Grade == 3 then 2 else $Grade")
        dispatch = ET.tostring(self.library("Dispatch"), encoding="unicode")
        for term in ("$Ware.objectmacro", "$Design.primarypurpose == purpose.fight", "$Design.class == $L.$Size",
                     "$L.$Home.dock.{$Design.docksize}", "$Y.canbuildmacro.{$M}", "$Types.indexof.{$M.ware}"):
            self.assertIn(term, dispatch)
        for lib in ("Receive", "Launch"):
            self.assertIn("if $L.$Size? then $L.$Size else class.ship_s", self.library(lib).find("do_if").get("value"))
        for lib in ("Land", "Launch", "Ferry", "Rebase", "ServiceHull"):
            self.assertIsNotNone(self.library(lib).find(".//run_actions[@ref='CheckHangars']"))
            self.assertIn("Service.$BerthClear", ET.tostring(self.library(lib), encoding="unicode"))
        self.assertIn("$Bay.docked.count or $Bay.assignedship", ET.tostring(self.library("CheckHangars"), encoding="unicode"))

    def test_staff_requests_and_admiral_reserve_use_real_operations(self):
        assignment = ET.tostring(self.library("Assign"), encoding="unicode")
        self.assertIn("$Preference == 'hq' and @$Found.$Front.exists and ($Found.$Family ge 3 or $Found.$Type == 'HoldLine')", assignment)
        radio = self.md.find(".//cue[@name='RadioOrders']")
        self.assertIn("event.object == $Commander.assignedpilot", radio.find(".//check_value").get("value"))
        sections = {c.get("section") for c in radio.iter() if c.get("section")}
        branches = {cond.get("value").split("'")[1] for cond in radio.iter()
                    if cond.get("value", "").startswith("event.param ==")}
        self.assertEqual(sections, branches)
        self.assertEqual({e.get("choiceparam") for e in radio.iter("add_player_choice_sub")
                          if e.get("section") == "LC311_Act"},
                         {"[$Contract,$Revision,$Command.$Serial,0]"} |
                         {f"[$Contract,$Revision,this.$Ticket.$Serial,{i}]" for i in range(1, 7)})
        self.assertIn("$Plan == 6 and $D.$Grade == 7 and $D.$Groups == 3",
                      self.exact(self.library("PlanAccess"), "Service.$Permitted"))
        self.assertIn("$Plan == 6 and $Group == 3", self.exact(self.library("PlanRole"), "Service.$Role"))
        self.assertIn("$D.$Grade ge 6 and @$D.$Rotated and @Service.$Front",
                      ET.tostring(self.library("CommandMerit"), encoding="unicode"))
        self.assertEqual(self.exact(self.library("Conclude"), "$Points"),
                         "if $Success then (if @Service.$Command.$MultiPhase then 5 else 3) else (if @Service.$Command.$MultiPhase then 2 else 1)")

    def test_commission_and_after_action_report_are_scoped_to_the_current_file(self):
        actions = self.md.find(".//cue[@name='Personnel']/actions")
        report = next(n for n in actions if "'report'" in n.get("value", ""))
        self.assertIn("@event.param.{4} == $File.$PendingReport.{1}", report.get("value"))
        self.assertIsNotNone(report.find("remove_value[@name='$File.$PendingReport']"))
        self.assertIsNotNone(report.find("run_actions[@ref='Review']"))
        accept = next(n for n in actions if "'commission'" in n.get("value", ""))
        for term in ("@event.param.{4} == $File.$Rank", "not $Command?", "not $Releasing?", "$File.$Sanction lt 2",
                     "$Commander.trueowner == $Employer", "uivalue ge $Reputations.{$File.$Rank}"):
            self.assertIn(term, accept.get("value"))
        self.assertIsNone(accept.find("set_value[@name='$Post']"))
        self.assertIsNotNone(self.library("Sign").find(".//remove_value[@name='Service.$Commission']"))
        self.assertIsNotNone(self.library("Sanction").find(".//remove_value[@name='Service.$Commission']"))
        self.assertIn("not Service.$Command?", self.library("Participation").find("do_if").get("value"))
        self.assertEqual(self.exact(self.library("StandDown"), "Service.$Post"), "[Service.$Post,2].min")

    @staticmethod
    def guard(expression, facts):
        """Evaluate only comparisons and Boolean operators in a production MD guard."""
        import operator

        for name in sorted(facts, key=len, reverse=True):
            expression = expression.replace(name, repr(facts[name]))
        for source, target in (("ge", ">="), ("gt", ">"), ("le", "<="), ("lt", "<")):
            expression = expression.replace(f" {source} ", f" {target} ")
        compare = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.GtE: operator.ge,
                   ast.LtE: operator.le, ast.Gt: operator.gt, ast.Lt: operator.lt}

        def read(node):
            if isinstance(node, ast.Constant):
                return node.value
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                return not read(node.operand)
            if isinstance(node, ast.BoolOp):
                return (all if isinstance(node.op, ast.And) else any)([read(v) for v in node.values])
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                return compare[type(node.ops[0])](read(node.left), read(node.comparators[0]))
            raise AssertionError(ast.dump(node))

        return read(ast.parse(expression, mode="eval").body)

    def test_staff_plan_matrix_from_the_same_guard_used_on_dispatch_and_switch(self):
        access = self.exact(self.library("PlanAccess"), "Service.$Permitted")
        for lib in ("Deploy", "ChangePlan", "AdvancePlan"):
            self.assertIsNotNone(self.library(lib).find("run_actions[@ref='PlanAccess']"))
            self.assertIsNotNone(self.library(lib).find("run_actions[@ref='CommandSource']"))
        for grade in range(2, 8):
            for family, kind in ((1, "Patrol"), (2, "Escort"), (3, "Attack"), (4, "Attack"), (1, "HoldLine")):
                for trial in (False, True):
                    facts = {"$D.$Grade": grade, "$D.$Groups": 3, "$D.$Trial": trial,
                             "Service.$Family": family, "Service.$SeenType": kind, "@$D.$Front.exists": True}
                    expected = {1} if trial else {1, 2}
                    if not trial and kind != "HoldLine":
                        if grade >= 3 and family >= 3:
                            expected.add(3)
                        if grade >= 4:
                            expected.add(4)
                        if grade >= 5:
                            expected.add(5)
                        if grade == 7 and family >= 3:
                            expected.add(6)
                    actual = {plan for plan in range(8) if self.guard(access, {**facts, "$Plan": plan})}
                    self.assertEqual(actual, expected, facts)
        for missing in ({"@$D.$Front.exists": False}, {"$D.$Groups": 2}):
            self.assertFalse(self.guard(access, {**facts, "$D.$Trial": False, "$Plan": 6, "Service.$Family": 4,
                                                 "Service.$SeenType": "Attack", **missing}))

    def test_results_required_for_each_promotion_even_with_sufficient_xp(self):
        condition = self.library("Review").find("do_if").get("value")
        thresholds = ast.literal_eval(self.exact(self.library("InitRecords"), "Service.$Thresholds"))
        standing = ast.literal_eval(self.exact(self.library("InitRecords"), "Service.$Reputations"))
        merits = [("$F.$Families.keys.count", "$F.$Arrived"), ("$F.$Escorted", "$F.$Trial"),
                  ("@$F.$WingOps", "@$F.$Regrouped"), ("@$F.$SquadronOps", "@$F.$Relieved"),
                  ("@$F.$TaskFamilies", "@$F.$LossReport"), ("@$F.$FormationOps", "@$F.$Preserved")]
        facts = {key: 0 for pair in merits for key in pair}
        for rank, (count, evidence) in enumerate(merits, 2):
            facts.update({"$Next": rank, "$F.$Sanction?": False, "$F.$Sanction": 0, "$F.$XP": thresholds[rank - 1],
                          "Service.$Thresholds.{$Next}": thresholds[rank - 1], "Service.$Standing": standing[rank - 1],
                          "Service.$Reputations.{$Next}": standing[rank - 1]})
            self.assertFalse(self.guard(condition, facts))
            facts[count] = True if rank == 3 else 2
            self.assertFalse(self.guard(condition, facts))
            facts[evidence] = True
            self.assertTrue(self.guard(condition, facts))
            for invalid in ({count: 0}, {"$F.$XP": facts["$F.$XP"] - 1},
                            {"Service.$Standing": facts["Service.$Standing"] - 1},
                            {"$F.$Sanction?": True, "$F.$Sanction": 2}):
                self.assertFalse(self.guard(condition, {**facts, **invalid}), (rank, invalid))

    def test_switch_is_in_place_and_waits_for_exact_cancel_without_extending_authority(self):
        switch = self.library("ChangePlan")
        self.assertIn("$Plan != $D.$Plan", switch.find("do_if").get("value"))
        self.assertEqual(self.exact(switch, "$D.$Confirmed"), "false")
        step = self.library("AdvancePlan")
        for phase in (switch, step, self.library("IssuePlan")):
            for tag in ("commandeer_object", "release_commandeered_object", "set_owner",
                        "set_value[@name='$D.$Until']", "set_value[@name='$D.$Ships']"):
                self.assertIsNone(phase.find(".//" + tag))
        for term in ("$O.object != $U", "$O.id != $E.$Kind", "$O == $E.$Base", "$O.state != orderstate.critical",
                     "not $E.$Replace or not $E.$CancelAt?", "not Service.$Exclusive", "player.age lt $D.$SwitchBy"):
            self.assertIn(term, ET.tostring(step, encoding="unicode"))
        self.assertEqual([x.get("order") for x in step.iter("cancel_order")], ["$O"])
        self.assertIsNotNone(step.find("do_if[@value='$Live and not $Wait']/run_actions[@ref='IssuePlan']"))
        issue = self.library("IssuePlan")
        self.assertEqual(issue.findall(".//create_order"),
                         issue.findall(".//do_if[@value='not @$E.$Order.exists']//create_order"))
        monitor = self.md.find(".//cue[@name='Operations']")
        self.assertIsNotNone(monitor.find(".//do_if[@value='$Command.$Next?']/run_actions[@ref='AdvancePlan']"))
        self.assertIn("$Other != $Entry.$Base and $Other != @$Entry.$Order",
                      ET.tostring(self.library("QueueScope"), encoding="unicode"))

    def test_formation_links_and_verified_returns_before_advancement(self):
        edges = ET.tostring(self.library("CheckEdges"), encoding="unicode")
        for term in ("$Child.commander != $Edge.$Boss", "$Child.toplevelcommander != $Root", "$Child.job != $Edge.$Job",
                     "$Child.assignment != $Edge.$Role", "$Child.subordinategroupid != $Edge.$Group",
                     "subordinatesingroup.{$Edge.$Group}", "subordinategroupassignment.{$Edge.$Group}"):
            self.assertIn(term, edges)
        for lib in ("CheckDetail", "ReturnDetail"):
            self.assertIsNotNone(self.library(lib).find(".//run_actions[@ref='CheckEdges']"))
        release = self.library("ReturnDetail")
        self.assertIn("$E.$SeenBack + 3s", ET.tostring(release, encoding="unicode"))
        self.assertEqual(len(self.md.findall(".//run_actions[@ref='FileCommand']")), 1)
        file = self.library("FileCommand")
        self.assertIn("not @$D.$Posted", file.find("do_if").get("value"))
        self.assertIsNotNone(file.find(".//do_if[@value='not $F.$Campaigns.indexof.{$D.$Front}']//set_value[@name='$F.$FormationOps']"))
        self.assertIn("$All and $Manoeuvre", ET.tostring(self.library("ObserveCommand"), encoding="unicode"))
        self.assertIn("@Service.$Command.$LastMotion gt Service.$LastSample", self.exact(self.library("Participation"), "$Directing"))

    def test_line_defence_needs_a_real_subgoal_two_positions_and_two_roles(self):
        front = ET.tostring(self.library("Front"), encoding="unicode")
        for term in ("$Row.$DefendArea", "$Row.$EvaluationResult == 'performing'", "$Area.$Sector == $Ship.sector",
                     "$Ship.order.$destination.{2}.distanceto.{$Area.$Position}", "$Row.$StartTime"):
            self.assertIn(term, front)
        hold = self.library("HoldLine")
        for term in ("$Ship.speed gt 5m", "$U.order == $E.$Order", "$Escort and $Screen", "Service.$LineRadius",
                     "$D.$FirstPlan != $D.$Plan", "@$D.$Rotated", "$P.distanceto.{$D.$Checkpoint} ge 500m"):
            self.assertIn(term, ET.tostring(hold, encoding="unicode"))
        self.assertEqual(len(hold.findall(".//run_actions[@ref='Conclude']")), 1)
        for verb in ("create_ship", "create_order", "reward_player"):
            self.assertIsNone(hold.find(".//" + verb))

    def test_recover_only_original_ship_and_release_only_our_ferry_orders(self):
        recovery = ET.tostring(self.library("RecoverLease"), encoding="unicode")
        for term in ("$B.object == $Y", "$B.faction == $L.$Employer", "$B.macro == $L.$Macro", "$B.price == 0Cr",
                     "$Y.builds.todelete.indexof.{$B}", "not $B.buildobject.isconstruction", "not $B.isprocessing",
                     "$L.$Hull.idcode == $L.$Code", "$L.$Hull.macro == $L.$Macro", "$S.isnpcassignmentrestricted"):
            self.assertIn(term, recovery)
        for verb in ("find_ship", "set_owner", "create_order", "add_build_to_construct_ship", "teleport_player"):
            self.assertIsNone(self.library("RecoverLease").find(".//" + verb))
        for lib, design in (("Dispatch", "$Design"), ("TrySlot", "$L.$Macro")):
            self.assertIn("$Processor.canbuildmacro.{" + design + "}", ET.tostring(self.library(lib), encoding="unicode"))
        pickup = self.md.find(".//cue[@name='FerryPickup']/actions/do_if").get("value")
        for term in ("$Contract == @event.param2.{1}", "$Lease.$Hull == @event.param2.{3}",
                     "event.object == @$Lease.$Hull.assignedpilot", "$Lease.$Hull.dock.container == player.container"):
            self.assertIn(term, pickup)
        clear = self.library("ClearFerryOrders")
        self.assertEqual({e.get("order") for e in clear.iter("cancel_order")}, {"$L.$Departure", "$L.$Travel"})
        for node in clear.iter("do_if"):
            cancel = node.find("cancel_order")
            if cancel is not None:
                for term in (".object == $S", ".state != orderstate.critical"):
                    self.assertIn(cancel.get("order") + term, node.get("value"))
        self.assertIsNotNone(self.md.find(".//cue[@name='Restore']//event_game_loaded"))

    def test_return_does_not_release_a_new_reservation_after_detachment(self):
        release = self.library("ReturnDetail")
        reserved = release.find(".//do_if[@value='$E.$Reserved']")
        self.assertEqual(self.exact(reserved, "$E.$Detached"), "true")
        self.assertIsNotNone(reserved.find("do_if[@value='not $U.iscommandeered']/set_value[@name='$E.$Detached']"))
        ready = next(n.get("value") for n in release.iter("do_if") if n.find("set_value[@name='$E.$Released']") is not None)
        can_free = next(n.get("value") for n in reserved if n.find(".//release_commandeered_object") is not None)
        for detached in (True, False):
            for busy in (True, False):
                for outstanding in (True, False):
                    facts = {"$E.$Reserved": True, "@$E.$Order.exists": outstanding,
                             "@$E.$Detached": detached, "$U.iscommandeered": busy}
                    self.assertEqual(self.guard(ready, facts), not outstanding and (detached or not busy))
                    self.assertEqual(self.guard(can_free, facts), busy and not detached)

    def test_hq_reservations_and_actual_formation_flight_are_required(self):
        reserved = ET.tostring(self.library("CommittedForces"), encoding="unicode")
        for term in ("$G.$StandbyShips", "$G.$CurrentPhaseSubGoals", "$Row.$Cue.$Ships"):
            self.assertIn(term, reserved)
        for lib in ("DraftDetail", "Deploy", "IssuePlan"):
            source = ET.tostring(self.library(lib), encoding="unicode")
            self.assertIn('ref="CommittedForces"', source)
            self.assertIn("Service.$Committed.indexof.", source)
        self.assertIn("$D.$Groups == 3 and $Formation", ET.tostring(self.library("DraftDetail"), encoding="unicode"))
        monitor = ET.tostring(self.library("ObserveCommand"), encoding="unicode")
        for term in ("$Wingman.commander == $U", "$Wingman.order.id == 'Escort'", "$Wingman.order.$primarytarget == $D.$Target",
                     "$Pos.distanceto.{$Edge.$Pos} gt 50m", "$Manoeuvre and $Following", "$Edge.$Plan == $D.$Serial"):
            self.assertIn(term, monitor)
        self.assertIn("@$Old.$Travelled and @$E.$Travelled", ET.tostring(self.library("CommandMerit"), encoding="unicode"))
        switch = self.library("ChangePlan").find(".//do_for_each")
        self.assertLess(list(switch).index(next(n for n in switch if n.find("set_value[@name='$E.$Previous']") is not None)),
                        list(switch).index(switch.find("remove_value[@name='$E.$Travelled']")))

    def test_berth_changes_wait_for_exact_ferry_order_to_end(self):
        for lib in ("Rebase", "ServiceHull"):
            source = self.library(lib)
            self.assertIsNotNone(source.find(".//do_if[@value='not @$L.$Travel.exists']/remove_value[@name='$L.$Travel']"))
            self.assertIn("$L.$Travel.state != orderstate.critical", ET.tostring(source, encoding="unicode"))
        self.assertIn("$L.$Travel.state != orderstate.critical", ET.tostring(self.library("Homebound"), encoding="unicode"))

    def test_staff_prioritises_uncredited_operations_and_reports_groups_still_waiting(self):
        assignment = self.library("Assign")
        fresh = self.exact(assignment, "$NewFront")
        facts = {"$Preference": "hq", "@Service.$Commission": 6, "@$Found.$Front.exists": True,
                 "@Service.$File.$Campaigns.indexof.{$Found.$Front}": 0}
        self.assertTrue(self.guard(fresh, facts))
        for key, value in zip(facts, ["auto", 5, False, 1]):
            self.assertFalse(self.guard(fresh, {**facts, key: value}))
        self.assertIn("if $NewFront then 100 else 0", self.exact(assignment, "$Score"))
        self.assertIn("$Preference != 'hq' or $NewFront", ET.tostring(assignment, encoding="unicode"))
        monitor = self.library("ObserveCommand")
        self.assertIn("$D.$Groups - $Waiting.keys.count", self.exact(monitor, "$D.$Ready"))
        self.assertIsNotNone(monitor.find(".//do_if[@value='not $E.$Proof?']/set_value[@name='$Waiting.{$E.$Group}']"))
        self.assertIsNotNone(self.md.find(".//cue[@name='Restore']//remove_value[@name='this.$Unit.$Proof']"))
        self.assertIsNotNone(self.md.find(".//cue[@name='RadioOrders']//do_elseif[@value='$Releasing?']/add_player_choice_sub[@section='LC311_List']"))

    def test_return_needs_consecutive_live_samples_even_after_reload(self):
        restore = self.md.find(".//cue[@name='Restore']//do_for_each[@in='$Releasing.$Ships']")
        self.assertEqual({n.get("name") for n in restore.iter("remove_value")},
                         {"this.$Unit.$SeenBack", "this.$Unit.$Resumed"})
        returned = self.library("ReturnDetail").find(".//do_if[@value='$E.$Released?']")
        reset = returned.find("remove_value[@name='$E.$Resumed']")
        check = returned.find("do_if")
        self.assertLess(list(returned).index(reset), list(returned).index(check))
        self.assertIsNotNone(check.find(".//set_value[@name='$E.$Resumed']"))
        self.assertIsNotNone(returned.find("do_else/remove_value[@name='$E.$SeenBack']"))
        self.assertIsNotNone(returned.find("do_if[@value='@$E.$Resumed']/set_value[@name='$Back']"))
        facts = {"$U.iscommandeered": False, "Service.$Linked": True, "$U.assignedpilot": 4,
                 "$E.$Pilot": 4, "@$E.$Order.exists": False, "@$E.$Base.exists": True,
                 "$E.$Base.object": 2, "$U": 2, "$U.defaultorder": 7, "$E.$Base": 7,
                 "$U.order": 7, "@$E.$Base.isrunning": True}
        self.assertTrue(self.guard(check.get("value"), facts))
        for key in facts:
            value = not facts[key] if isinstance(facts[key], bool) else 99
            self.assertFalse(self.guard(check.get("value"), {**facts, key: value}), key)

    def test_reload_does_not_restart_the_pending_plan_or_overwrite_its_orders(self):
        restore = self.md.find(".//cue[@name='Restore']//do_if[@value='$Command?']")
        start = next(n for n in restore if n.find("set_value[@name='$Command.$Start']") is not None)
        self.assertFalse(self.guard(start.get("value"), {"$Command.$LastProof?": False, "$Command.$Start?": True}))
        for name in ("$Command.$Until", "$Command.$SwitchBy", "$Command.$Next", "this.$Unit.$Order",
                     "this.$Unit.$CancelAt", "this.$Unit.$Base", "$Command.$Checkpoint"):
            self.assertIsNone(restore.find(f".//*[@name='{name}']"))
        phase = self.library("AdvancePlan")
        wait = next(n for n in phase.iter("do_elseif") if "$U.order != $E.$Base" in n.get("value"))
        self.assertIsNotNone(wait.find("set_value[@name='$Wait'][@exact='true']"))
        self.assertIn("not $U.order.isrunning", wait.get("value"))

    def test_ferry_keeps_old_destination_until_confirmed_cancellation(self):
        home = self.library("Homebound")
        locate = next(n for n in home.iter("do_if") if n.find("run_actions[@ref='LocateWharf']") is not None)
        self.assertIsNotNone(locate.find(".//set_value[@name='$L.$Home']"))
        facts = {"@$L.$Travel.exists": True, "$L.$DepotCheck?": False, "player.age": 30, "$L.$DepotCheck": 10}
        self.assertFalse(self.guard(locate.get("value"), facts))
        self.assertTrue(self.guard(locate.get("value"), {**facts, "@$L.$Travel.exists": False}))
        depart = next(n for n in home if n.find("create_order") is not None)
        for term in ("not @$L.$Travel.exists", "not @$L.$Departure.exists", "not @$L.$Repair.exists",
                     "player.ship != $L.$Hull", "player.occupiedship != $L.$Hull", "player.controlled != $L.$Hull"):
            self.assertIn(term, depart.get("value"))
        recovery = ET.tostring(self.library("RecoverLease"), encoding="unicode")
        self.assertIn("@$L.$Resume != 'delivery' and not @$L.$Travel.exists", recovery)
        self.assertIn("not $S.assignedpilot and not $L.$Staffed?", recovery)
        self.assertIn("$L.$BoardRequest.trueowner != $L.$Employer", ET.tostring(self.library("HangarTick"), encoding="unicode"))
        for cue in ("FerryPickup", "FerryContact"):
            self.assertIn("player.container.trueowner == $Employer",
                          ET.tostring(self.md.find(f".//cue[@name='{cue}']"), encoding="unicode"))
