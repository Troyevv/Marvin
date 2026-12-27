package dev.marvin.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun DotIcon(modifier: Modifier) {
    val light = MaterialTheme.colorScheme.primary
    Canvas(modifier) {
        val r = size.minDimension / 2
        drawCircle(Brush.radialGradient(listOf(Color.White, light, light.copy(.65f)),
            center - androidx.compose.ui.geometry.Offset(.25f * r, .57f * r), radius = r * 1.65f))
        for (x in listOf(-.36f, .36f)) drawCircle(Color(0xff142032), r * .13f, center.copy(x = center.x + x * r))
    }
}

@Composable
internal fun Portrait(pet: Resident, modifier: Modifier) {
    if (pet.id == DOT) return DotIcon(modifier.padding(5.dp))
    val assets = LocalContext.current.assets
    val portrait by produceState<ImageBitmap?>(null, pet) {
        value = withContext(Dispatchers.IO) { Residents.portrait(assets, pet).asImageBitmap() }
    }
    portrait?.let { Image(it, null, modifier) } ?: Spacer(modifier)
}

@Composable
internal fun CharacterSetting(amber: Boolean, change: (Resident) -> Unit) {
    val current = LocalPet.current
    var picker by rememberSaveable { mutableStateOf(false) }
    val c = MaterialTheme.colorScheme
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(c.primary.copy(.08f))
        .clickable { picker = true }.padding(14.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
        Portrait(current, Modifier.size(52.dp))
        Column(Modifier.weight(1f)) {
            Text("Персонаж", fontFamily = brand)
            Text(current.name, color = c.primary)
        }
        Icon(androidx.compose.ui.res.painterResource(R.drawable.ic_caret_right), null, tint = c.primary)
    }
    if (!picker) return
    Dialog(onDismissRequest = { picker = false }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.widthIn(max = 580.dp).fillMaxWidth().fillMaxHeight(), color = c.background) {
            var id by rememberSaveable { mutableStateOf(current.id) }
            val selected = Residents.resolve(id)
            Column(Modifier.safeDrawingPadding().padding(horizontal = 18.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Heading("Персонаж")
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = { picker = false }) { Text("Отмена") }
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    key(id) {
                        if (id == DOT) DotHorizon(amber, Modifier.fillMaxWidth().height(170.dp))
                        else PreviewPet(selected)
                    }
                    Text(selected.name + " · " + selected.role, color = c.primary, fontFamily = brand)
                    Residents.all.chunked(3).forEach { group ->
                        Row(horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                            group.forEach { pet ->
                                val active = pet.id == id
                                val shape = RoundedCornerShape(18.dp)
                                Column(Modifier.weight(1f).clip(shape).background(c.primary.copy(if (active) .16f else .05f))
                                    .border(if (active) 2.dp else 1.dp, c.primary.copy(if (active) 1f else .16f), shape)
                                    .clickable { id = pet.id }.padding(vertical = 8.dp),
                                    horizontalAlignment = Alignment.CenterHorizontally) {
                                    Portrait(pet, Modifier.size(57.dp))
                                    Text(pet.name, color = if (active) c.primary else c.onSurface)
                                }
                            }
                        }
                    }
                    Text("Выбор действует на этом устройстве. Для редкой сцены коснитесь питомца на главной.",
                        style = MaterialTheme.typography.bodyMedium, color = c.onSurfaceVariant)
                }
                Button(onClick = { change(selected); picker = false }, modifier = Modifier.fillMaxWidth().padding(vertical = 9.dp)) {
                    Text("Готово")
                }
            }
        }
    }
}

@Composable
private fun PreviewPet(pet: Resident) {
    val assets = LocalContext.current.assets
    val catalogue by produceState(emptyList<Pair<String, String>>(), pet) {
        value = withContext(Dispatchers.IO) { PetBook(assets, pet).catalogue.toList() }
    }
    var index by rememberSaveable { mutableIntStateOf(-1) }
    var menu by remember { mutableStateOf(false) }
    var label by remember { mutableStateOf("") }
    PetStage(pet, Modifier.fillMaxWidth().aspectRatio(1.85f).clip(RoundedCornerShape(20.dp)),
        preview = catalogue.getOrNull(index)?.first, interactive = false) { label = it }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) {
            OutlinedButton(onClick = { menu = true }, enabled = catalogue.isNotEmpty(), shape = CircleShape) {
                Text(if (index < 0) "По времени суток" else "${index + 1} / ${catalogue.size}")
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text("По времени суток") }, onClick = { menu = false; index = -1 })
                catalogue.forEachIndexed { pos, item ->
                    DropdownMenuItem(text = { Text("${pos + 1} · ${item.second}") },
                        onClick = { menu = false; index = pos })
                }
            }
        }
        TextButton(enabled = catalogue.isNotEmpty(), onClick = { index = (index + 1) % catalogue.size }) { Text("Далее") }
    }
    if (index >= 0) Text(label, style = MaterialTheme.typography.bodyMedium)
}
